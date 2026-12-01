#!/usr/bin/env python3
"""Ретраи Telegram API (инцидент 01.12.2026: 429 «Too Many Requests: retry after 5»
ронял прогон пострера, пост не публиковался).

Контракт: 429/5xx/сетевые ошибки → пауза по parameters.retry_after и повтор
(до MAX_API_ATTEMPTS); неретраибельные 4xx → сразу ошибка без пауз.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import poster_private as pp  # noqa: E402
import src.telegram_content as tc  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200, raise_value_error: bool = False):
        self._payload = payload
        self.status_code = status_code
        self._raise = raise_value_error

    def json(self):
        if self._raise:
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, responses: list[FakeResponse]):
        self._responses = list(responses)
        self.calls = 0

    def post(self, *args, **kwargs):
        self.calls += 1
        if not self._responses:
            raise AssertionError("лишний вызов Telegram API")
        return self._responses.pop(0)


@pytest.fixture
def sleeps(monkeypatch):
    recorded: list[float] = []
    monkeypatch.setattr(tc.time, "sleep", lambda s: recorded.append(s))
    monkeypatch.setattr(pp.time, "sleep", lambda s: recorded.append(s))
    return recorded


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("TELEGRAM_PRIVATE_CHANNEL", "-100500")


def _429(retry_after=5) -> FakeResponse:
    return FakeResponse(
        {
            "ok": False,
            "error_code": 429,
            "description": "Too Many Requests: retry after %d" % retry_after,
            "parameters": {"retry_after": retry_after},
        },
        status_code=429,
    )


def test_429_retries_and_succeeds(monkeypatch, env, sleeps):
    monkeypatch.setattr(tc, "_sess", FakeSession([_429(5), FakeResponse({"ok": True, "result": {}})]))
    data = tc._api("sendMessage", chat_id="-100", text="hi")
    assert data["ok"] is True
    assert sleeps == [5.0]


def test_429_gives_up_after_max_attempts(monkeypatch, env, sleeps):
    sess = FakeSession([_429(1), _429(1), _429(1)])
    monkeypatch.setattr(tc, "_sess", sess)
    with pytest.raises(RuntimeError) as exc:
        tc._api("sendMessage", chat_id="-100", text="hi")
    assert "Too Many Requests" in str(exc.value)
    assert sess.calls == tc.MAX_API_ATTEMPTS
    assert len(sleeps) == tc.MAX_API_ATTEMPTS - 1


def test_400_is_not_retried(monkeypatch, env, sleeps):
    monkeypatch.setattr(
        tc,
        "_sess",
        FakeSession([FakeResponse({"ok": False, "description": "Bad Request: chat not found"}, 400)]),
    )
    with pytest.raises(RuntimeError):
        tc._api("sendMessage", chat_id="-100", text="hi")
    assert sleeps == []


def test_retry_after_is_clamped(monkeypatch):
    import src.telegram_content as mod

    assert mod._retry_after_seconds({"parameters": {"retry_after": 3600}}, 0) == mod.MAX_RETRY_AFTER
    assert mod._retry_after_seconds({"parameters": {"retry_after": 0}}, 0) == 1.0
    # без parameters — экспоненциальный бэкофф
    assert mod._retry_after_seconds({}, 0) == 1.0
    assert mod._retry_after_seconds({}, 1) == 2.0


def test_publish_post_with_buttons_survives_429(monkeypatch, env, sleeps):
    monkeypatch.setattr(
        tc, "_sess", FakeSession([_429(3), FakeResponse({"ok": True, "result": {"message_id": 1}})])
    )
    assert tc.publish_post_with_buttons("тестовый пост", buttons=None) is True
    assert sleeps == [3.0]


def test_send_message_in_poster_retries(monkeypatch, env, sleeps):
    monkeypatch.setattr(
        pp,
        "_sess",
        FakeSession([_429(2), FakeResponse({"ok": True, "result": {"message_id": 2}})]),
    )
    assert pp.send_message("-100500", "текст", "123:fake") is True
    assert sleeps == [2.0]


def test_send_message_in_poster_fails_non_retryable(monkeypatch, env, sleeps):
    monkeypatch.setattr(
        pp,
        "_sess",
        FakeSession([FakeResponse({"ok": False, "description": "Bad Request: text is empty"}, 400)]),
    )
    assert pp.send_message("-100500", "", "123:fake") is False
    assert sleeps == []
