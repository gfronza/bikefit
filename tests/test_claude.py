import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import anthropic
import httpx2
import keyring
import pytest

from bikefit.claude import (
    CHECK_TIMEOUT_S,
    DEFAULT_MODEL,
    KEYCHAIN_ACCOUNT,
    KEYCHAIN_SERVICE,
    ClaudeCall,
    api_key,
    check_connection,
    client_for,
    save_api_key,
)
from bikefit.errors import ClaudeError, StorageError
from bikefit.storage import Storage

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
KEY = "sk-ant-test-0123456789"


class FakeApi:
    """The Messages API behind the real SDK, answering from `respond` with no network."""

    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response] | None = None):
        self.requests: list[httpx2.Request] = []
        self._respond = respond or self.answer

    @staticmethod
    def answer(request: httpx2.Request) -> httpx2.Response:
        model = json.loads(request.content)["model"]
        return httpx2.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": "OK"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 17, "output_tokens": 5},
            },
        )

    def client(self, key: str) -> anthropic.Anthropic:
        def handle(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            return self._respond(request)

        return anthropic.Anthropic(
            api_key=key,
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle)),
        )


def sent_key(request: httpx2.Request) -> str:
    """The API key the SDK sent, whichever header carries it."""
    return request.headers.get("x-api-key") or request.headers["authorization"].removeprefix(
        "Bearer "
    )


def error(status: int, kind: str) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda request: httpx2.Response(
        status, json={"type": "error", "error": {"type": kind, "message": "nope"}}
    )


def test_a_saved_key_goes_to_the_keychain() -> None:  # AC-37
    save_api_key(f"  {KEY}\n")

    assert keyring.get_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT) == KEY
    assert api_key() == (KEY, "Keychain")


def test_a_blank_key_is_refused() -> None:
    with pytest.raises(ClaudeError, match="type an API key"):
        save_api_key("   ")


def test_the_environment_key_is_used_when_the_keychain_has_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # AC-37
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    api = FakeApi()

    call = check_connection(DEFAULT_MODEL, lambda: NOW, api.client)

    assert sent_key(api.requests[0]) == "sk-ant-from-env"
    assert call == ClaudeCall(NOW, "connection test", DEFAULT_MODEL, 17, 5)


def test_the_keychain_key_wins_over_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    save_api_key(KEY)
    api = FakeApi()

    check_connection(DEFAULT_MODEL, lambda: NOW, api.client)

    assert sent_key(api.requests[0]) == KEY


def test_the_call_uses_the_given_model() -> None:  # AC-38
    save_api_key(KEY)
    api = FakeApi()

    call = check_connection("claude-sonnet-5-5", lambda: NOW, api.client)

    assert json.loads(api.requests[0].content)["model"] == "claude-sonnet-5-5"
    assert call.model == "claude-sonnet-5-5"


def test_without_any_key_no_call_is_made() -> None:
    api = FakeApi()

    with pytest.raises(ClaudeError, match="no API key: save one in Settings or set"):
        check_connection(DEFAULT_MODEL, lambda: NOW, api.client)

    assert api.requests == []


def unreachable(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("no route", request=request)


@pytest.mark.parametrize(
    ("respond", "message"),
    [
        (error(401, "authentication_error"), "the API key was refused"),
        (error(403, "permission_error"), f"the API key may not use {DEFAULT_MODEL}"),
        (error(404, "not_found_error"), f"there is no model {DEFAULT_MODEL}"),
        (error(429, "rate_limit_error"), "rate limited by the Claude API"),
        (error(529, "overloaded_error"), "the Claude API answered 529"),
        (unreachable, "can't reach the Claude API; check the network connection"),
    ],
)
def test_a_failed_call_says_why(
    respond: Callable[[httpx2.Request], httpx2.Response], message: str
) -> None:
    save_api_key(KEY)

    with pytest.raises(ClaudeError, match=message):
        check_connection(DEFAULT_MODEL, lambda: NOW, FakeApi(respond).client)


def test_the_model_id_defaults_and_survives_reopening(tmp_path: Path) -> None:  # FR-41
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        assert storage.model_id() == "claude-opus-5-5"
        storage.set_model_id(" claude-sonnet-5-5 ")
        storage.set_model_id("claude-haiku-5-5")

    with Storage(path) as storage:
        assert storage.model_id() == "claude-haiku-5-5"
        with pytest.raises(StorageError, match="type a model ID"):
            storage.set_model_id("  ")
        assert storage.model_id() == "claude-haiku-5-5"


def test_every_call_is_recorded(tmp_path: Path) -> None:  # AC-34
    path = tmp_path / "bikefit.db"
    calls = [
        ClaudeCall(NOW, "connection test", "claude-opus-5-5", 17, 5),
        ClaudeCall(NOW, "recommendations", "claude-sonnet-5-5", 2400, 900),
    ]
    with Storage(path) as storage:
        for call in calls:
            storage.add_claude_call(call)

    with Storage(path) as storage:
        assert storage.claude_calls() == calls


def test_the_record_names_the_model_that_answered() -> None:  # FR-35
    save_api_key(KEY)

    def answered_by_another(request: httpx2.Request) -> httpx2.Response:
        response = FakeApi.answer(request)
        body = json.loads(response.content) | {"model": "claude-opus-5"}
        return httpx2.Response(200, json=body)

    call = check_connection(DEFAULT_MODEL, lambda: NOW, FakeApi(answered_by_another).client)

    assert call.model == "claude-opus-5"


def test_a_connection_test_gives_up_quickly() -> None:
    save_api_key(KEY)
    api = FakeApi()

    check_connection(DEFAULT_MODEL, lambda: NOW, api.client)

    assert api.requests[0].extensions["timeout"]["read"] == CHECK_TIMEOUT_S


def through_the_real_client(
    respond: Callable[[httpx2.Request], httpx2.Response], seen: list[httpx2.Request]
) -> Callable[[str], anthropic.Anthropic]:
    """The app's own client factory, with only the network swapped out."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return respond(request)

    transport = httpx2.MockTransport(handle)
    return lambda key: client_for(key).with_options(
        http_client=anthropic.DefaultHttpxClient(transport=transport)
    )


def test_the_app_sends_the_keychain_key_whatever_else_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # FR-40: no SDK-side credential lookup
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "a-token")
    save_api_key(KEY)
    seen: list[httpx2.Request] = []

    check_connection(DEFAULT_MODEL, lambda: NOW, through_the_real_client(FakeApi.answer, seen))

    assert sent_key(seen[0]) == KEY
    assert client_for(KEY).auth_token is None


def test_a_timed_out_connection_test_is_not_retried() -> None:
    save_api_key(KEY)
    seen: list[httpx2.Request] = []

    def hang(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("no answer", request=request)

    with pytest.raises(ClaudeError, match="can't reach the Claude API"):
        check_connection(DEFAULT_MODEL, lambda: NOW, through_the_real_client(hang, seen))

    assert len(seen) == 1
    assert seen[0].extensions["timeout"]["read"] == CHECK_TIMEOUT_S
