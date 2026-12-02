import os,tempfile,zipfile
from defusedxml import ElementTree as ET
from .text_service import check_text
from .visual_service import check_image

MAX_TEXT_CHARS = 100000
MAX_PDF_PAGES = 50
MAX_ZIP_ENTRY_BYTES = 20 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024
_CRITICAL_PII = {'PHONE_NUMBER', 'PHYSICAL_LOCATION', 'GROOMING_SECRECY', 'FINANCIAL_IDENTIFIER'}


def _pii_signal(text):
    """Run the same PII/contact policy used for typed text on extracted text."""
    if not text or not text.strip():
        return None
    try:
        from .pii_service import scan_pii
        pii = scan_pii(text)
    except Exception:
        return {'partial_safety_failure': True, 'category': 'DOC_PII', 'errors': ['document_pii_scan_failed']}
    if not pii.get('detected'):
        return None
    cats = list(pii.get('categories') or [])
    sig = {'category': 'DOC_PII', 'errors': ['document_pii_detected:' + ','.join(cats)]}
    if pii.get('policy_action') == 'BLOCK' and _CRITICAL_PII.intersection(cats):
        sig['deterministic_ocr_pii'] = True
    else:
        # Non-critical PII (for example a link): never a silent ALLOW.
        sig['partial_safety_failure'] = True
    return sig


def _text_signals(text, truncated=False):
    sigs = [check_text(text[:MAX_TEXT_CHARS])]
    pii = _pii_signal(text[:MAX_TEXT_CHARS])
    if pii:
        sigs.append(pii)
    if truncated:
        sigs.append({'partial_safety_failure': True, 'category': 'DOC_TRUNCATED', 'errors': ['document_truncated']})
    return sigs


def _merge(signals, partial=False):
    out = {
        'adult_score': 0.0,
        'violence_score': 0.0,
        'weapon_score': 0.0,
        'toxicity_score': 0.0,
        'general_score': 0.0,
        'category': 'FILE',
        'partial_safety_failure': partial,
        'total_safety_failure': False,
        'sources': [],
        'model_signals': {},
    }
    errors = []
    for s in signals:
        if not s:
            continue
        for k in ['adult_score', 'violence_score', 'weapon_score', 'toxicity_score', 'general_score']:
            out[k] = max(out[k], float(s.get(k, 0) or 0))
        if s.get('partial_safety_failure'):
            out['partial_safety_failure'] = True
        if s.get('total_safety_failure'):
            out['total_safety_failure'] = True
        out['sources'].append(s.get('category', 'UNKNOWN'))
        if isinstance(s.get('model_signals'), dict):
            out['model_signals'].update(s['model_signals'])
        for e in s.get('errors') or []:
            if e not in errors:
                errors.append(e)
        for k, v in s.items():
            if k.endswith('_score') and k not in out:
                out[k] = v
                out['model_signals'][k] = v
            elif (k.startswith('deterministic_') or k.startswith('ocr_')) and k != 'deterministic_only':
                # Hard-block flags must survive the merge (booleans OR together).
                if isinstance(v, bool):
                    out[k] = bool(out.get(k)) or v
                elif k not in out:
                    out[k] = v
    if errors:
        out['errors'] = errors

    out['category'] = 'ADULT' if out['adult_score'] >= .4 else ('WEAPON' if out['weapon_score'] >= .45 else 'FILE')
    return out


def _read_member(z, info):
    """Read one zip member with a hard size cap, even if the header lies."""
    if info.file_size > MAX_ZIP_ENTRY_BYTES:
        raise ValueError('zip_entry_too_large')
    with z.open(info) as f:
        data = f.read(MAX_ZIP_ENTRY_BYTES + 1)
    if len(data) > MAX_ZIP_ENTRY_BYTES:
        raise ValueError('zip_entry_too_large')
    return data


def _docx(path):
    sig = []
    partial = False
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if sum(max(0, i.file_size) for i in infos) > MAX_ZIP_TOTAL_BYTES or any(i.file_size > MAX_ZIP_ENTRY_BYTES for i in infos):
            return _merge([{'partial_safety_failure': True, 'category': 'DOCX_ZIP_LIMIT', 'errors': ['docx_zip_too_large']}], partial=True)
        by_name = {i.filename: i for i in infos}
        try:
            root = ET.fromstring(_read_member(z, by_name['word/document.xml']))
            text = ' '.join((n.text or '') for n in root.iter() if n.text)
            sig.extend(_text_signals(text, truncated=len(text) > MAX_TEXT_CHARS))
        except Exception:
            sig.append({'partial_safety_failure': True, 'category': 'DOCX_TEXT'})
            partial = True
        media_files = [n for n in z.namelist() if n.startswith('word/media/')]
        if len(media_files) > 20:
            partial = True
        for name in media_files[:20]:
            suffix = os.path.splitext(name)[1].lower()
            if suffix not in {'.jpg', '.jpeg', '.png', '.webp'}:
                continue
            fd, tmp = tempfile.mkstemp(suffix=suffix)
            os.close(fd)
            try:
                with open(tmp, 'wb') as f:
                    f.write(_read_member(z, by_name[name]))
                sig.append(check_image(tmp))
            except ValueError:
                partial = True
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    return _merge(sig, partial=partial)

def _pdf(path):
    # Text is AI-moderated, but the PDF remains REVIEW because arbitrary page graphics are not rendered/scanned here.
    try:
        from pypdf import PdfReader
        r=PdfReader(path)
        text=' '.join((p.extract_text() or '') for p in r.pages[:MAX_PDF_PAGES])
        truncated=len(r.pages)>MAX_PDF_PAGES or len(text)>MAX_TEXT_CHARS
        return _merge(_text_signals(text,truncated=truncated),partial=True)
    except Exception:return _merge([],partial=True)

def check_document(path,ext):
    ext=ext.lower().lstrip('.')
    if ext=='txt':
        try:
            with open(path,'r',encoding='utf-8',errors='ignore') as f:text=f.read(MAX_TEXT_CHARS+1)
            return _merge(_text_signals(text,truncated=len(text)>MAX_TEXT_CHARS))
        except Exception:return _merge([],partial=True)
    if ext=='docx':return _docx(path)
    if ext=='pdf':return _pdf(path)
    return {'adult_score':0,'general_score':0,'category':'FILE','partial_safety_failure':True,'total_safety_failure':False}
