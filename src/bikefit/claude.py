"""The Claude connection: API key (FR-40), model ID (FR-41) and a record of every call (FR-35)."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

import anthropic
import keyring
from keyring.errors import KeyringError

from bikefit.errors import ClaudeError

DEFAULT_MODEL = "claude-opus-5-5"
KEYCHAIN_SERVICE = "BikeFit"
KEYCHAIN_ACCOUNT = "anthropic-api-key"
ENV_KEY = "ANTHROPIC_API_KEY"
CHECK_TIMEOUT_S = 30.0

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
    if (found := api_key()) is None:
        raise ClaudeError(f"no API key: save one in Settings or set {ENV_KEY}")
    key, _ = found
    try:
        # A quick check: one 30 s attempt, not the SDK's 10 minutes with retries.
        response = (
            make_client(key)
            .with_options(timeout=CHECK_TIMEOUT_S, max_retries=0)
            .messages.create(
                model=model,
                max_tokens=1024,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": "Reply with the single word OK."}],
            )
        )
    except anthropic.AuthenticationError as err:
        raise ClaudeError("the API key was refused") from err
    except anthropic.PermissionDeniedError as err:
        raise ClaudeError(f"the API key may not use {model}") from err
    except anthropic.NotFoundError as err:
        raise ClaudeError(f"there is no model {model}") from err
    except anthropic.RateLimitError as err:
        raise ClaudeError("rate limited by the Claude API; try again in a minute") from err
    except anthropic.APIStatusError as err:
        raise ClaudeError(f"the Claude API answered {err.status_code}: {err.message}") from err
    except anthropic.APIConnectionError as err:
        raise ClaudeError("can't reach the Claude API; check the network connection") from err
    return ClaudeCall(
        created_at=now(),
        purpose="connection test",
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
    )
