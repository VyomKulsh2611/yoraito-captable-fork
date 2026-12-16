"""The model request helper: a server error (5xx) is tried again, the final error keeps the server's own words,
and a client error (4xx) is not retried."""
import io
import json
import urllib.error

import pytest

from yoraito_captable import llm


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code, body):
    return urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(json.dumps(body).encode()))


def test_a_crashed_runner_is_tried_again(monkeypatch):
    answers = [_http_error(500, {"error": "model runner has unexpectedly stopped"}), Reply(b'{"message": {"content": "OK"}}')]
    calls, waits = [], []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    assert llm._post_json("http://x/api/chat", {"a": 1}, sleep=waits.append) == {"message": {"content": "OK"}}
    assert len(calls) == 2 and waits == [2.0]


def test_the_final_error_keeps_the_servers_message(monkeypatch):
    waits = []

    def fake_urlopen(request, timeout):
        raise _http_error(500, {"error": "model runner has unexpectedly stopped"})

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match="HTTP 500: model runner has unexpectedly stopped"):
        llm._post_json("http://x/api/chat", {}, sleep=waits.append)
    assert waits == list(llm.RETRY_WAITS)


def test_a_client_error_is_not_retried(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(1)
        raise _http_error(400, {"error": {"type": "invalid_request_error", "message": "max_tokens is too large"}})

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match="HTTP 400: max_tokens is too large"):
        llm._post_json("http://x/v1/messages", {}, sleep=lambda s: None)
    assert calls == [1]
