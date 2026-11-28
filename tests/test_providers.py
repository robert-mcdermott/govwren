"""The assistant's three protocols, each spoken to a stand-in server that records what it is
sent (ADR-0011)."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from govwren.config import AssistantConfig, ConfigError, parse_config
from govwren.core.sigv4 import sign
from govwren.providers import AssistantError, ask

ASKED = [{"role": "system", "content": "Answer briefly."}, {"role": "user", "content": "Hello?"}]


@dataclass
class Stand:
    """A stand-in model server: answers each path as told, and remembers each request."""

    base: str = ""
    answers: dict[str, tuple[int, Any]] = field(default_factory=dict)
    seen: list[dict[str, Any]] = field(default_factory=list)

    @property
    def last(self) -> dict[str, Any]:
        return self.seen[-1]


@pytest.fixture
def stand() -> Iterator[Stand]:
    found = Stand()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            headers = {k.lower(): v for k, v in self.headers.items()}
            found.seen.append({"path": self.path, "headers": headers,
                               "body": json.loads(body or b"{}")})  # fmt: skip
            status, answer = found.answers.get(
                self.path, (404, {"error": {"message": "No such path"}})
            )
            self.send_response(status)
            if status in (301, 302):
                self.send_header("Location", "https://elsewhere.example/")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    found.base = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield found
    finally:
        server.shutdown()


def test_chat_completions_sends_no_temperature_unless_one_is_set(stand: Stand) -> None:
    stand.answers["/v1/chat/completions"] = (200, {"choices": [{"message": {"content": "Hi."}}]})
    config = AssistantConfig(url=stand.base + "/v1", model="local-7b")
    assert ask(config, ASKED, env={}) == "Hi."
    sent = stand.last
    assert sent["body"] == {"model": "local-7b", "messages": ASKED}
    assert "authorization" not in sent["headers"]
    ask(replace(config, temperature=0.2), ASKED, env={"GOVWREN_ASSISTANT_KEY": "k-1"})
    assert stand.last["body"]["temperature"] == 0.2
    assert stand.last["headers"]["authorization"] == "Bearer k-1"


def test_anthropic_messages_are_sent_and_only_text_is_kept(stand: Stand) -> None:
    stand.answers["/v1/messages"] = (200, {
        "content": [{"type": "thinking", "thinking": ""},
                    {"type": "text", "text": "Approved [1]."}],
        "stop_reason": "end_turn"})  # fmt: skip
    config = AssistantConfig(provider="anthropic", url=stand.base, model="claude-opus-5-5")
    assert ask(config, ASKED, env={"GOVWREN_ASSISTANT_KEY": "sk-1"}) == "Approved [1]."
    sent = stand.last
    assert sent["path"] == "/v1/messages"
    assert (
        sent["headers"]["x-api-key"] == "sk-1"
        and sent["headers"]["anthropic-version"] == "2023-06-01"
    )
    assert sent["body"] == {"model": "claude-opus-5-5", "max_tokens": 4000,
                            "system": "Answer briefly.",
                            "messages": [{"role": "user", "content": "Hello?"}]}  # fmt: skip
    stand.answers["/v1/messages"] = (200, {"content": [], "stop_reason": "refusal"})
    with pytest.raises(AssistantError, match="declined"):
        ask(config, ASKED, env={})
    # Anthropic's own service, with no key: nothing is sent.
    with pytest.raises(AssistantError, match="needs a key"):
        ask(replace(config, url=""), ASKED, env={})


def test_bedrock_converse_with_an_api_key_or_signed_access_keys(stand: Stand) -> None:
    model = "arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-opus-5-5"
    path = (
        "/model/"
        + "arn%3Aaws%3Abedrock%3Aus-west-2%3A111122223333%3Ainference-profile%2F"
        + "us.anthropic.claude-opus-5-5"
        + "/converse"
    )
    stand.answers[path] = (200, {"output": {"message": {"role": "assistant", "content": [
        {"reasoningContent": {"reasoningText": {"text": "hidden"}}},
        {"text": "Yes, for Internal data [2]."}]}},
        "stopReason": "end_turn"})  # fmt: skip
    config = AssistantConfig(provider="bedrock", url=stand.base, model=model, region="us-west-2")
    said = ask(config, ASKED, env={"AWS_BEARER_TOKEN_BEDROCK": "bedrock-key"})
    assert said == "Yes, for Internal data [2]."
    sent = stand.last
    assert sent["path"] == path and sent["headers"]["authorization"] == "Bearer bedrock-key"
    assert sent["body"] == {"messages": [{"role": "user", "content": [{"text": "Hello?"}]}],
                            "inferenceConfig": {"maxTokens": 4000},
                            "system": [{"text": "Answer briefly."}]}  # fmt: skip

    keys = {
        "AWS_ACCESS_KEY_ID": "AKIDEXAMPLE",
        "AWS_SECRET_ACCESS_KEY": "secret",
        "AWS_SESSION_TOKEN": "session",
    }
    ask(replace(config, temperature=0.5), ASKED, env=keys)
    sent = stand.last
    assert (
        sent["headers"]["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
        and "/us-west-2/bedrock/aws4_request" in sent["headers"]["authorization"]
    )
    assert sent["headers"]["x-amz-security-token"] == "session" and sent["headers"]["x-amz-date"]
    assert sent["body"]["inferenceConfig"] == {"maxTokens": 4000, "temperature": 0.5}

    stand.answers[path] = (
        200,
        {"output": {"message": {"content": []}}, "stopReason": "guardrail_intervened"},
    )
    with pytest.raises(AssistantError, match="safeguards"):
        ask(config, ASKED, env=keys)
    with pytest.raises(AssistantError, match="needs a key"):
        ask(config, ASKED, env={})


def test_a_refusal_says_why_and_a_redirect_is_not_followed(stand: Stand) -> None:
    config = AssistantConfig(provider="anthropic", url=stand.base, model="m")
    stand.answers["/v1/messages"] = (400, {"type": "error", "error": {
        "type": "invalid_request_error",
        "message": "temperature is not supported for this model"}})  # fmt: skip
    with pytest.raises(AssistantError, match="answered 400: temperature is not supported"):
        ask(config, ASKED, env={})
    stand.answers["/v1/messages"] = (302, {})
    with pytest.raises(AssistantError, match="answered 302"):
        ask(config, ASKED, env={"GOVWREN_ASSISTANT_KEY": "sk-1"})
    assert len(stand.seen) == 2  # the key went nowhere else


@pytest.mark.parametrize(("method", "url", "signature"), [
    ("GET", "https://example.amazonaws.com/",
     "5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"),
    ("POST", "https://example.amazonaws.com/",
     "5da7c1a2acd57cee7505fc6676e4e544621c30862966e37dddb68e92efbe5d6b"),
    ("GET", "https://example.amazonaws.com/?Param2=value2&Param1=value1",
     "b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"),
])  # fmt: skip
def test_signature_version_4_matches_the_published_vectors(
    method: str, url: str, signature: str
) -> None:
    """get-vanilla, post-vanilla, and get-vanilla-query-order-key-case from AWS's test suite."""
    headers = sign(method, url, {"Host": "example.amazonaws.com"}, b"", access_key="AKIDEXAMPLE",
                   secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", region="us-east-1",
                   service="service", now=datetime(2015, 8, 30, 12, 36, tzinfo=UTC))  # fmt: skip
    assert headers["Authorization"].endswith(f"Signature={signature}")


def test_the_configuration_says_which_provider_and_checks_it(tmp_path: Path) -> None:
    def parsed(raw: dict[str, Any], env: dict[str, str] | None = None) -> AssistantConfig:
        return parse_config({"assistant": raw}, base_dir=tmp_path, env=env or {}).assistant

    assert not parsed({}).enabled and parsed({}).provider == "openai"
    assert (
        parsed({"provider": "anthropic", "model": "claude-opus-5-5"}).endpoint
        == "https://api.anthropic.com"
    )
    bedrock = parsed({"provider": "bedrock", "model": "m", "region": "us-gov-west-1"})
    assert (
        bedrock.enabled
        and bedrock.endpoint == "https://bedrock-runtime.us-gov-west-1.amazonaws.com"
    )
    assert parsed({}, {"GOVWREN_ASSISTANT_PROVIDER": "anthropic", "GOVWREN_ASSISTANT_MODEL": "m",
                       "GOVWREN_ASSISTANT_TEMPERATURE": "0.3"}).temperature == 0.3  # fmt: skip
    for wrong in (
        {"provider": "gemini", "model": "m"},
        {"provider": "anthropic"},
        {"provider": "bedrock", "model": "m"},
        {"provider": "bedrock", "model": "m", "region": "us-west-2.attacker.example"},
        {"provider": "anthropic", "model": "m", "url": "http://models.example.org"},
        {"provider": "anthropic", "model": "m", "temperature": 3},
        {"provider": "anthropic", "model": "m", "max_tokens": 0},
    ):
        with pytest.raises(ConfigError):
            parsed(wrong)
