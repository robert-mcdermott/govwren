"""The protocols the assistant speaks, over plain HTTP: no vendor's SDK (ADR-0011).

- ``openai``: the chat completions interface, which OpenAI, most gateways, and servers such as
  Ollama, vLLM, and LM Studio offer. ``url`` is the API root, such as https://api.openai.com/v1.
- ``anthropic``: Anthropic's Messages API, at Anthropic's own service unless ``url`` names
  another server that speaks it.
- ``bedrock``: Amazon Bedrock's Converse API in ``region``, with a Bedrock API key sent as a
  bearer token, or AWS access keys from the environment signing the request.

Every call is one question and one whole answer: nothing is streamed and no tools are offered.
A sampling temperature is sent only when the configuration sets one, since many current models
refuse it. Redirects are refused, so that a key never follows one, and each call has a limit on
its whole length.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

from govwren.config import AssistantConfig
from govwren.core import net
from govwren.core.errors import GovWrenError
from govwren.core.sigv4 import sign

Messages = list[dict[str, str]]
MAX_ANSWER_BYTES = 2_000_000
ANTHROPIC_VERSION = "2023-06-01"


class AssistantError(GovWrenError):
    """The assistant could not be asked, or did not answer usefully."""


def ask(config: AssistantConfig, messages: Messages, env: Mapping[str, str] | None = None) -> str:
    """Ask the configured model, and return the words of its answer."""
    env = os.environ if env is None else env
    if config.provider == "anthropic":
        return _anthropic(config, messages, env)
    if config.provider == "bedrock":
        return _bedrock(config, messages, env)
    return _openai(config, messages, env)


def _split(messages: Messages) -> tuple[str, Messages]:
    """The system instructions, and the rest of the conversation."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    return system, [m for m in messages if m["role"] != "system"]


def _why(error: urllib.error.HTTPError) -> str:
    """The reason a server gave for refusing, in a few words, if it gave one."""
    try:
        said = json.loads(error.read(4000) or b"{}")
    except (OSError, ValueError):
        return ""
    if not isinstance(said, dict):
        return ""
    inner = said.get("error")
    message = inner.get("message") if isinstance(inner, dict) else said.get("message")
    return f": {str(message)[:200]}" if message else ""


def _post(config: AssistantConfig, url: str, body: bytes, headers: dict[str, str]) -> Any:
    request = urllib.request.Request(  # noqa: S310 (the address is the configuration's)
        url, data=body, headers={"User-Agent": "GovWren", **headers}, method="POST"
    )
    seconds = config.timeout_seconds

    def fetch() -> Any:
        with net.opener().open(request, timeout=seconds) as answer:
            return json.loads(net.read_within(answer, MAX_ANSWER_BYTES, seconds))

    try:
        return net.within(seconds + 5, fetch)
    except urllib.error.HTTPError as error:
        raise AssistantError(
            f"The assistant's server answered {error.code}{_why(error)}."
        ) from error
    except (OSError, ValueError) as error:
        raise AssistantError("The assistant could not be reached.") from error


def _sampling(config: AssistantConfig, name: str = "temperature") -> dict[str, float]:
    return {name: config.temperature} if config.temperature is not None else {}


def _openai(config: AssistantConfig, messages: Messages, env: Mapping[str, str]) -> str:
    headers = {"Content-Type": "application/json"}
    key = env.get(config.key_env, "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = {"model": config.model, "messages": messages, **_sampling(config)}
    found = _post(config, config.endpoint + "/chat/completions", json.dumps(body).encode(), headers)
    try:
        said = found["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        raise AssistantError("The assistant's answer could not be read.") from error
    if not isinstance(said, str):
        raise AssistantError("The assistant gave no answer.")
    return said


def _anthropic(config: AssistantConfig, messages: Messages, env: Mapping[str, str]) -> str:
    key = env.get(config.key_env, "")
    if not key and not config.url:
        raise AssistantError(f"Anthropic's API needs a key: put it in {config.key_env}.")
    system, rest = _split(messages)
    body: dict[str, Any] = {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "messages": [{"role": m["role"], "content": m["content"]} for m in rest],
        **_sampling(config),
    }
    if system:
        body["system"] = system
    headers = {"Content-Type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
    if key:
        headers["x-api-key"] = key
    found = _post(config, config.endpoint + "/v1/messages", json.dumps(body).encode(), headers)
    if not isinstance(found, dict):
        raise AssistantError("The assistant's answer could not be read.")
    if found.get("stop_reason") == "refusal":
        raise AssistantError("The model declined to answer.")
    blocks = found.get("content") if isinstance(found.get("content"), list) else []
    # Only text: a model that thinks first sends its thinking in blocks of their own.
    said = "".join(
        b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
    )
    if not said and found.get("stop_reason") == "max_tokens":
        raise AssistantError("The answer was cut off: raise max_tokens under [assistant].")
    return said


def _bedrock(config: AssistantConfig, messages: Messages, env: Mapping[str, str]) -> str:
    system, rest = _split(messages)
    body: dict[str, Any] = {
        "messages": [{"role": m["role"], "content": [{"text": m["content"]}]} for m in rest],
        "inferenceConfig": {"maxTokens": config.max_tokens, **_sampling(config)},
    }
    if system:
        body["system"] = [{"text": system}]
    raw = json.dumps(body).encode()
    url = f"{config.endpoint}/model/{quote(config.model, safe='')}/converse"
    headers = {"Content-Type": "application/json"}
    token = env.get(config.key_env) or env.get("AWS_BEARER_TOKEN_BEDROCK")
    if token:
        headers["Authorization"] = f"Bearer {token}"  # an Amazon Bedrock API key
    else:
        access, secret = env.get("AWS_ACCESS_KEY_ID"), env.get("AWS_SECRET_ACCESS_KEY")
        if not (access and secret):
            raise AssistantError(
                "Bedrock needs a key: an Amazon Bedrock API key in AWS_BEARER_TOKEN_BEDROCK "
                f"or {config.key_env}, or AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY."
            )
        headers = sign(
            "POST",
            url,
            {"content-type": "application/json", "host": urlsplit(url).netloc},
            raw,
            access_key=access,
            secret_key=secret,
            session_token=env.get("AWS_SESSION_TOKEN"),
            region=config.region,
            service="bedrock",
        )
    found = _post(config, url, raw, headers)
    if not isinstance(found, dict):
        raise AssistantError("The assistant's answer could not be read.")
    stop = found.get("stopReason")
    if stop in ("guardrail_intervened", "content_filtered"):
        raise AssistantError("The model's safeguards stopped the answer.")
    content = ((found.get("output") or {}).get("message") or {}).get("content") or []
    # Only text: a model that reasons first sends that in blocks of its own.
    said = "".join(
        b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)
    )
    if not said and stop == "max_tokens":
        raise AssistantError("The answer was cut off: raise max_tokens under [assistant].")
    return said
