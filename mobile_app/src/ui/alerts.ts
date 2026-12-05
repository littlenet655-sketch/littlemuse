import { Alert, Platform } from 'react-native';

export interface AlertActionOption {
  label: string;
  style?: 'default' | 'destructive' | 'cancel';
  onPress?: () => void;
}

/** Web-safe informational alert. */
export function showAlert(title: string, message?: string): void {
  if (Platform.OS === 'web') {
    if (typeof globalThis.alert === 'function') {
      globalThis.alert(message ? `${title}\n\n${message}` : title);
    }
    return;
  }
  Alert.alert(title, message);
}

/** Web-safe two-button confirmation dialog. */
export function confirmAlert(
  title: string,
  message: string,
  onConfirm: () => void,
  confirmLabel = 'Confirm',
  destructive = true,
): void {
  if (Platform.OS === 'web') {
    const ok = typeof globalThis.confirm === 'function'
      ? globalThis.confirm(message ? `${title}\n\n${message}` : title)
      : true;
    if (ok) onConfirm();
    return;
  }
  Alert.alert(title, message, [
    { text: 'Cancel', style: 'cancel' },
    { text: confirmLabel, style: destructive ? 'destructive' : 'default', onPress: onConfirm },
  ]);
}

/** Web-safe multi-option action menu (falls back to numbered prompt on web). */
export function showActionAlert(title: string, message: string, options: AlertActionOption[]): void {
  if (Platform.OS === 'web') {
    const actionable = options.filter((o) => o.style !== 'cancel' && o.onPress);
    if (actionable.length === 0) {
      showAlert(title, message);
      return;
    }
    if (actionable.length === 1) {
      const only = actionable[0]!;
      confirmAlert(title, message, only.onPress!, only.label, only.style === 'destructive');
      return;
    }
    const listing = actionable.map((o, i) => `${i + 1}. ${o.label}`).join('\n');
    const raw = typeof globalThis.prompt === 'function'
      ? globalThis.prompt(`${title}\n\n${message}\n\n${listing}\n\nEnter a number (1-${actionable.length}):`, '1')
      : null;
    if (raw == null) return;
    const idx = Number.parseInt(raw.trim(), 10) - 1;
    const chosen = idx >= 0 && idx < actionable.length ? actionable[idx] : undefined;
    chosen?.onPress?.();
    return;
  }
  Alert.alert(
    title,
    message,
    options.map((o) => ({ text: o.label, style: o.style, onPress: o.onPress })),
  );
}
