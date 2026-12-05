"""A retried chat send must not duplicate, and must not hang after a blocked send."""
import inspect
import time

import pytest
from flask import g

import mobile.api as api
from app import app
from safety.policy import Decision


@pytest.fixture
def send(monkeypatch):
    view = next(f for name, f in app.view_functions.items() if name.endswith("mobile_kids_chat"))
    view = inspect.unwrap(view)
    inserted = []
    verdict = {"action": "ALLOW"}

    def execute(*args, **kwargs):
        inserted.append(1)
        return {"child_message_id": len(inserted)}

    for name, fake in {
        "_child_gate": lambda *a: None,
        "conversation": lambda *a: 7,
        "can_interact": lambda *a: True,
        "scan_pii": lambda text: {},
        "evaluate": lambda *a: ({}, Decision(verdict["action"], 0.0, "test")),
        "fetch_all": lambda *a: [],
        "execute": execute,
        "record": lambda *a: None,
        "notify": lambda *a: None,
        "parent_notify": lambda *a: None,
    }.items():
        monkeypatch.setattr(api, name, fake)

    def call(message_id):
        body = {"message_text": "hello", "client_message_id": message_id}
        with app.test_request_context(method="POST", json=body):
            g.mobile_user = {"user_id": 1, "full_name": "Kid"}
            result = view(2)
        response, status = result if isinstance(result, tuple) else (result, 200)
        return status, response.get_json()

    call.inserted, call.verdict = inserted, verdict
    return call


def test_retry_of_an_accepted_send_does_not_duplicate(send):
    first = send("accepted")
    assert send("accepted") == first
    assert len(send.inserted) == 1


def test_retry_of_a_blocked_send_answers_at_once(send):
    send.verdict["action"] = "BLOCK"
    assert send("blocked")[0] == 400
    started = time.monotonic()
    assert send("blocked")[0] == 400
    assert time.monotonic() - started < 5
    assert send.inserted == []
