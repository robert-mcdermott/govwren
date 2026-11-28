"""What other systems use: tokens, the checkpoint, and webhooks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from govwren import ask as asking
from govwren import assistant
from govwren.access.policy import current
from govwren.api.common import database, envelope, reading, writing
from govwren.api.problems import problem
from govwren.core.errors import PermissionDenied
from govwren.integration import checkpoint, registry, signals, tokens, webhooks
from govwren.inventory.registry import find_any

router = APIRouter(prefix="/api/v1", tags=["integration"])
DATA_CLASS = Query(
    None, description="A data class: is the record approved for data this sensitive?"
)


@router.get("/checkpoint/{ref}", summary="Is this reference approved, for what data, until when?")
def ask_checkpoint(
    request: Request, ref: str, data_class: str | None = DATA_CLASS
) -> dict[str, Any]:
    """For a system that is given a GovWren reference and must decide whether to proceed.
    The answer is the record's standing: ``approved``, ``status``, ``approved_until``, and
    the data class it covers. With ``data_class``, ``allowed`` says whether the record is
    approved and covers data that sensitive. Nothing about the record's content is given,
    so any signed-in person or token may ask about any reference. ``name`` is null unless
    the asker may see the record, and someone else's draft answers 404."""
    principal = current(request)
    with reading(request) as session:
        return envelope(checkpoint.check(session, principal, ref, data_class))


class TokenBody(BaseModel):
    name: str = Field(default="", max_length=200)
    scope: str = Field(default="", max_length=40)
    expires_on: str | None = None


def _in_person(request: Request) -> Any:
    """Tokens are managed by a person who has signed in, never by another token."""
    principal = current(request)
    if getattr(request.state, "token_scope", None) is not None:
        raise PermissionDenied("Sign in to manage tokens. A token cannot make or revoke tokens.")
    return principal


@router.get("/tokens", summary="Your API tokens")
def list_tokens(request: Request) -> dict[str, Any]:
    principal = _in_person(request)
    with reading(request) as session:
        return envelope(
            {
                "tokens": tokens.mine(session, principal),
                "scopes": [{"key": key, "label": label} for key, label in tokens.SCOPES.items()],
            }
        )


@router.post("/tokens", status_code=201, summary="Make an API token")
def create_token(request: Request, body: TokenBody) -> dict[str, Any]:
    """The answer holds ``token``, the secret itself. It is shown this once and cannot be
    read again: only its hash is kept. Send it as ``Authorization: Bearer <token>``."""
    principal = _in_person(request)
    with writing(request, principal.actor) as session:
        row, secret = tokens.create(session, principal, body.model_dump())
        return envelope({**tokens.view(row), "token": secret})


@router.delete("/tokens/{token_id}", summary="Revoke an API token")
def revoke_token(request: Request, token_id: int) -> dict[str, Any]:
    principal = _in_person(request)
    with writing(request, principal.actor) as session:
        tokens.revoke(session, principal, token_id)
        return envelope({"tokens": tokens.mine(session, principal)})


@router.get("/admin/tokens", summary="Everyone's API tokens")
def all_tokens(request: Request) -> dict[str, Any]:
    principal = _in_person(request)
    with reading(request) as session:
        return envelope({"tokens": tokens.everyones(session, principal)})


class WebhookBody(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    topics: list[str] | None = None
    active: bool | None = None


@router.get("/admin/webhooks", summary="The webhooks, and how their deliveries are going")
def list_webhooks(request: Request) -> dict[str, Any]:
    principal = current(request)
    with reading(request) as session:
        return envelope(webhooks.listing(session, principal))


@router.post("/admin/webhooks", status_code=201, summary="Add a webhook")
def create_webhook(request: Request, body: WebhookBody) -> dict[str, Any]:
    """The answer holds ``secret``, shown this once. Each delivery is signed with it: the
    ``X-GovWren-Signature`` header is ``sha256=`` and the HMAC-SHA256 of the
    ``X-GovWren-Timestamp`` header, a dot, and the body."""
    principal = current(request)
    with writing(request, principal.actor) as session:
        row, secret = webhooks.create(session, principal, body.model_dump(exclude_none=True))
        return envelope({**webhooks.view(session, row), "secret": secret})


@router.patch("/admin/webhooks/{webhook_id}", summary="Change a webhook, or switch it off or on")
def change_webhook(request: Request, webhook_id: int, body: WebhookBody) -> dict[str, Any]:
    principal = current(request)
    with writing(request, principal.actor) as session:
        row = webhooks.change(
            session,
            principal,
            webhooks.find(session, webhook_id),
            body.model_dump(exclude_none=True),
        )
        return envelope(webhooks.view(session, row))


@router.delete("/admin/webhooks/{webhook_id}", summary="Remove a webhook")
def remove_webhook(request: Request, webhook_id: int) -> dict[str, Any]:
    principal = current(request)
    with writing(request, principal.actor) as session:
        webhooks.remove(session, principal, webhooks.find(session, webhook_id))
        return envelope(webhooks.listing(session, principal))


@router.post("/admin/webhooks/{webhook_id}/test", summary="Send a test delivery now")
def test_webhook(request: Request, webhook_id: int) -> dict[str, Any]:
    principal = current(request)
    send = getattr(request.app.state, "webhook_send", webhooks._post)
    return envelope({"result": webhooks.send_test(database(request), principal, webhook_id, send)})


class SignalBody(BaseModel):
    ref: str = Field(description="The record the result is about, such as MDL-0007 or UC-0042")
    title: str = Field(max_length=400, description="What was checked")
    source: str = Field(max_length=200, description="The tool sending it")
    result: str = Field(default="info", description="pass, warn, fail, or info")
    kind: str = Field(default="other", description="evaluation, monitoring, scan, or other")
    summary: str | None = Field(default=None, max_length=8000)
    url: str | None = Field(default=None, description="Where the full result can be read")
    dated_on: str | None = None
    good_until: str | None = None


@router.post("/signals", status_code=201, summary="Push a result onto a record as evidence")
def push_signal(request: Request, body: SignalBody) -> dict[str, Any]:
    """For another tool to hand in what it found: an evaluation result, a monitoring report,
    a scan. It is kept as evidence on the record, and the record's owners are told if the
    result is ``warn`` or ``fail``. Send a summary, never data. The answer gives the
    reference of the evidence and nothing about the record.

    Use a token with the ``signal`` scope, which can do nothing else. It pushes onto a
    record its account can see in full, or onto any record if its account reads everything
    (an auditor, governance, or an administrator). A record it may not push onto is answered
    exactly as one that does not exist."""
    principal = current(request)
    with writing(request, principal.actor) as session:
        return envelope(
            signals.push(session, principal, body.model_dump(), anywhere=principal.reads_all)
        )


@router.get("/records/{ref}/suggestions", summary="What a connected registry suggests for a record")
def list_suggestions(request: Request, ref: str) -> dict[str, Any]:
    """Each suggestion names a field, what the record says now, and what the registry says.
    Nothing changes until someone who can edit the record accepts one."""
    principal = current(request)
    with reading(request) as session:
        record_type, record = find_any(session, ref)
        return envelope(registry.for_record(session, principal, record_type, record))


@router.post("/suggestions/{suggestion_id}/accept", summary="Make the change a suggestion proposes")
def accept_suggestion(request: Request, suggestion_id: int) -> dict[str, Any]:
    principal = current(request)
    with writing(request, principal.actor) as session:
        model = registry.accept(session, principal, suggestion_id)
        return envelope({"ref": model.ref, "version": model.version})


@router.post("/suggestions/{suggestion_id}/dismiss", summary="Leave the record as it is")
def dismiss_suggestion(request: Request, suggestion_id: int) -> dict[str, Any]:
    """The same suggestion is not made again."""
    principal = current(request)
    with database(request).bookkeeping() as session:
        model = registry.dismiss(session, principal, suggestion_id)
        return envelope({"ref": model.ref})


class DescriptionBody(BaseModel):
    description: str = Field(max_length=8000)


def _answered(request: Request, found: dict[str, Any]) -> Any:
    """What the assistant gave, or a plain refusal once the exchange has been saved."""
    if "failed" in found:
        return problem(502, found["failed"], instance=request.url.path)
    return envelope(found)


def _ask(request: Request) -> Any:
    return getattr(request.app.state, "assistant_ask", assistant.ask_server)


@router.post("/assistant/draft", summary="Suggested answers to the request form")
def assistant_draft(request: Request, body: DescriptionBody) -> Any:
    """Only where an assistant is configured; otherwise 404. From a few sentences in the
    person's own words, suggests answers the form would accept. Nothing is saved: the
    answers are for the person to read, correct, and submit."""
    principal = current(request)
    config = request.app.state.config.assistant
    with reading(request) as session:
        prepared = assistant.prepare_draft(session, principal, config, body.description)
    answer, error = assistant.call(config, prepared, _ask(request))  # no session is open
    with writing(request, principal.actor) as session:
        found = assistant.finish_draft(session, principal, config, prepared, answer, error)
    return _answered(request, found)


@router.post("/reviews/{ref}/summary", summary="The assistant's summary of a review")
def assistant_summary(request: Request, ref: str) -> Any:
    """Only where an assistant is configured; otherwise 404. For the people reviewing and
    deciding. A request above the configured data class is never sent."""
    from govwren.review import service as reviews

    principal = current(request)
    config = request.app.state.config.assistant
    with reading(request) as session:
        review = reviews.find(session, principal, ref)
        prepared = assistant.prepare_summary(session, principal, config, review)
    answer, error = assistant.call(config, prepared, _ask(request))  # no session is open
    with writing(request, principal.actor) as session:
        found = assistant.finish_summary(session, principal, config, prepared, answer, error)
    return _answered(request, found)


class QuestionBody(BaseModel):
    question: str = Field(max_length=2000, description="The question, in the person's own words")


@router.post("/ask", summary="Ask GovWren a question")
def ask_question(request: Request, body: QuestionBody) -> Any:
    """Only where an assistant is configured and an administrator has turned Ask GovWren on;
    otherwise 404. GovWren finds the records and policies that bear on the question, among
    those the person may see, and the assistant answers from them. The answer cites its
    sources as [1], [2], and ``sources`` lists them with where each can be read. Nothing is
    changed but the record that the question was asked."""
    principal = current(request)
    config = request.app.state.config.assistant
    with asking.in_flight(principal) as waiting:
        with reading(request) as session:
            prepared = asking.prepare(session, principal, config, body.question, waiting)
        answer, error = assistant.call(config, prepared, _ask(request))  # no session is open
        with writing(request, principal.actor) as session:
            found = asking.finish(session, principal, config, prepared, answer, error)
    return _answered(request, found)


class AskSettingsBody(BaseModel):
    enabled: bool | None = None
    audience: str | None = Field(default=None, max_length=40)


@router.get("/admin/assistant", summary="The assistant as configured, and Ask GovWren's switch")
def assistant_settings(request: Request) -> dict[str, Any]:
    config = request.app.state.config.assistant
    with reading(request) as session:
        return envelope(asking.admin_view(session, config))


@router.put("/admin/assistant", summary="Turn Ask GovWren on or off, or change who may ask")
def change_assistant_settings(request: Request, body: AskSettingsBody) -> dict[str, Any]:
    """``audience`` is ``everyone`` or ``staff``: governance, reviewers, auditors, and
    administrators. Ask GovWren does nothing unless an assistant is configured."""
    principal = current(request)
    config = request.app.state.config.assistant
    with writing(request, principal.actor) as session:
        asking.change(session, principal, body.model_dump(exclude_none=True))
        return envelope(asking.admin_view(session, config))


@router.get("/assistant/exchanges", summary="What has been asked of the assistant")
def assistant_exchanges(request: Request) -> dict[str, Any]:
    principal = current(request)
    config = request.app.state.config.assistant
    with reading(request) as session:
        return envelope(
            {
                "enabled": config.enabled,
                "model": config.model,
                "max_data_class": config.max_data_class,
                "exchanges": assistant.exchanges(session, principal),
            }
        )
