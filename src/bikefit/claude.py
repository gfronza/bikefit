"""The Claude connection: API key (FR-40), model ID (FR-41) and a record of every call (FR-35)."""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import anthropic
import keyring
from anthropic.types.beta import (
    BetaFallbackMessageIterationUsage,
    BetaMessage,
    BetaMessageIterationUsage,
)
from keyring.errors import KeyringError

from bikefit.errors import ClaudeError

DEFAULT_MODEL = "claude-opus-5-5"
KEYCHAIN_SERVICE = "BikeFit"
KEYCHAIN_ACCOUNT = "anthropic-api-key"
ENV_KEY = "ANTHROPIC_API_KEY"
CHECK_TIMEOUT_S = 30.0
FALLBACK_BETA = "server-side-fallback-2026-07-01"

type ClientFactory = Callable[[str], anthropic.Anthropic]


@dataclass(frozen=True, slots=True)
class ClaudeCall:
    """FR-35: what each call cost, by model."""

    created_at: datetime
    purpose: str
    model: str
    input_tokens: int
    output_tokens: int


def save_api_key(key: str) -> None:
    """FR-40: the key goes to the Keychain only, never to the database, logs or reports."""
    if not (key := key.strip()):
        raise ClaudeError("type an API key")
    try:
        keyring.set_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT, key)
    except KeyringError as err:
        raise ClaudeError(f"can't save the key to the Keychain: {err}") from err


def api_key() -> tuple[str, str] | None:
    """The key and where it came from: the Keychain, else `ANTHROPIC_API_KEY`."""
    try:
        stored = keyring.get_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
    except KeyringError as err:
        raise ClaudeError(f"can't read the Keychain: {err}") from err
    if stored:
        return stored, "Keychain"
    if from_env := os.environ.get(ENV_KEY, "").strip():
        return from_env, ENV_KEY
    return None


def client_for(key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=key)


def check_connection(
    model: str, now: Callable[[], datetime], make_client: ClientFactory = client_for
) -> ClaudeCall:
    """Send the smallest useful request, to prove the key and the model ID work."""
    try:
        # A quick check: one 30 s attempt, not the SDK's 10 minutes with retries.
        response = (
            make_client(require_key())
            .with_options(timeout=CHECK_TIMEOUT_S, max_retries=0)
            .messages.create(
                model=model,
                max_tokens=1024,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": "Reply with the single word OK."}],
            )
        )
    except anthropic.APIError as err:
        raise explain(err, model) from err
    return ClaudeCall(
        created_at=now(),
        purpose="connection test",
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
    )


class UnusableAnswer(ClaudeError):
    """Claude answered, so tokens were spent, but the answer can't be used."""

    def __init__(self, message: str, calls: tuple[ClaudeCall, ...]) -> None:
        super().__init__(message)
        self.calls = calls


def require_key() -> str:
    if (found := api_key()) is None:
        raise ClaudeError(f"no API key: save one in Settings or set {ENV_KEY}")
    return found[0]


def explain(err: anthropic.APIError, model: str) -> ClaudeError:
    """Say what went wrong in words the rider can act on."""
    match err:
        case anthropic.AuthenticationError():
            return ClaudeError("the API key was refused")
        case anthropic.PermissionDeniedError():
            return ClaudeError(f"the API key may not use {model}")
        case anthropic.NotFoundError():
            return ClaudeError(f"there is no model {model}")
        case anthropic.RateLimitError():
            return ClaudeError("rate limited by the Claude API; try again in a minute")
        case anthropic.APIStatusError():
            return ClaudeError(f"the Claude API answered {err.status_code}: {err.message}")
        case anthropic.APIConnectionError():
            return ClaudeError("can't reach the Claude API; check the network connection")
    return ClaudeError(f"the Claude API failed: {err.message}")


def calls_in(
    message: BetaMessage, purpose: str, now: Callable[[], datetime]
) -> tuple[ClaudeCall, ...]:
    """FR-35: one record per model that ran. After a refusal fallback, the declining model's
    attempt is billed too, and the top-level usage counts only the model that answered."""
    at = now()
    if not (iterations := message.usage.iterations):
        usage = message.usage
        return (ClaudeCall(at, purpose, message.model, usage.input_tokens, usage.output_tokens),)
    return tuple(
        ClaudeCall(at, purpose, hop.model or message.model, hop.input_tokens, hop.output_tokens)
        for hop in iterations
        if isinstance(hop, BetaMessageIterationUsage | BetaFallbackMessageIterationUsage)
    )


@dataclass(frozen=True, slots=True)
class Answer:
    data: Any
    """The JSON Claude wrote, in the shape of the schema it was given."""
    model: str
    """The model that wrote it, which a refusal fallback may have changed."""
    calls: tuple[ClaudeCall, ...]


def ask_json(
    *,
    purpose: str,
    system: str,
    content: str,
    schema: dict[str, Any],
    max_tokens: int,
    model: str,
    now: Callable[[], datetime],
    make_client: ClientFactory,
) -> Answer:
    """One streamed call whose answer must follow `schema` (structured outputs)."""
    try:
        with make_client(require_key()).beta.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema}},
            # A declined request is re-run on another model rather than lost.
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIError as err:
        raise explain(err, model) from err
    calls = calls_in(message, purpose, now)
    if message.stop_reason == "refusal":
        raise UnusableAnswer("Claude declined to answer", calls)
    if message.stop_reason == "max_tokens":
        raise UnusableAnswer("Claude's answer was cut off", calls)
    text = "".join(block.text for block in message.content if block.type == "text")
    try:
        data = json.loads(text)
    except ValueError as err:
        raise UnusableAnswer(f"Claude's answer can't be used ({err})", calls) from err
    return Answer(data, message.model, calls)


@dataclass(frozen=True, slots=True)
class Outcome[T]:
    value: T | None
    problem: str | None
    """Why there's no value (FR-34); None when there is one."""
    calls: tuple[ClaudeCall, ...]
    """What Claude was paid for, to record even when the answer is unusable (FR-35)."""


def settle[T](ask: Callable[[], tuple[T, tuple[ClaudeCall, ...]]]) -> Outcome[T]:
    """Run a Claude request, turning its failure into a reason instead of an exception."""
    try:
        value, calls = ask()
    except UnusableAnswer as err:
        return Outcome(None, str(err), err.calls)
    except ClaudeError as err:
        return Outcome(None, str(err), ())
    return Outcome(value, None, calls)
