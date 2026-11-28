"""Ask GovWren: off until an administrator turns it on, and only ever told what the person
asking may see."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from govwren import ask, assistant
from govwren.assurance import policies
from govwren.config import AssistantConfig
from govwren.core.errors import Invalid, NotFound, PermissionDenied, TooMany
from govwren.db.engine import Database
from govwren.db.models import AssistantExchange
from govwren.inventory import records
from govwren.inventory.registry import USE_CASE, find
from govwren.program import settings
from tests.conftest import Instance
from tests.people import ME, People
from tests.test_inventory import Stock, make_stock, who
from tests.test_policies import TEXT, in_force

Clients = Callable[[str | None], TestClient]
pytestmark = pytest.mark.usefixtures("program")
ON = AssistantConfig(url="https://models.example.org/v1", model="local-7b")  # up to Internal
LOOSE = replace(ON, max_data_class="protected")


class Model:
    """Stands in for the model server: says what it is told to, and remembers what it saw."""

    def __init__(self, says: Any = "It is approved for Protected data [1].") -> None:
        self.says = says
        self.saw: list[str] = []

    def __call__(self, config: AssistantConfig, messages: list[dict[str, str]]) -> str:
        self.saw.append(json.dumps(messages))
        if isinstance(self.says, Exception):
            raise self.says
        return str(self.says)

    @property
    def payload(self) -> dict[str, Any]:
        return dict(json.loads(json.loads(self.saw[-1])[1]["content"]))

    @property
    def sources(self) -> list[dict[str, Any]]:
        return list(self.payload["sources"])


@pytest.fixture
def stock(db: Database, people: People) -> Stock:
    return make_stock(db, people)


def turn_on(db: Database, audience: str = "everyone") -> None:
    with db.write(ME.actor) as session:
        settings.put(session, ask.SETTING, {"enabled": True, "audience": audience})


def asked(db: Database, people: People, role: str, question: str, config=ON, model=None):  # type: ignore[no-untyped-def]
    model = model or Model()
    principal = who(db, people, role)
    with db.write(principal.actor) as session:
        found = ask.ask(session, principal, config, question, model)
    return found, model


def test_it_is_off_until_an_administrator_turns_it_on(
    as_role: Clients, instance: Instance, stock: Stock
) -> None:
    member = as_role("member")
    app = member.app
    question = {"question": "Is Lumen Assistant approved for patient data?"}
    assert as_role(None).get("/api/v1/meta").json()["data"]["ask"] is None
    assert member.post("/api/v1/ask", json=question).status_code == 404  # no assistant at all
    app.state.config = replace(instance.config, assistant=ON)  # type: ignore[attr-defined]
    app.state.assistant_ask = Model()  # type: ignore[attr-defined]
    try:
        admin = as_role("admin")
        shown = admin.get("/api/v1/admin/assistant").json()["data"]
        assert shown["configured"] and shown["ask"] == {"enabled": False, "audience": "everyone"}
        assert as_role(None).get("/api/v1/meta").json()["data"]["ask"] is None
        assert member.post("/api/v1/ask", json=question).status_code == 404  # configured, but off

        assert (
            as_role("governance").put("/api/v1/admin/assistant", json={"enabled": True}).status_code
            == 403
        )
        wrong = admin.put("/api/v1/admin/assistant", json={"audience": "martians"})
        assert wrong.status_code == 422
        assert admin.put("/api/v1/admin/assistant", json={"enabled": True}).json()["data"][
            "ask"
        ] == {
            "enabled": True,
            "audience": "everyone",
        }
        assert as_role(None).get("/api/v1/meta").json()["data"]["ask"] == "everyone"
        answered = member.post("/api/v1/ask", json=question)
        assert answered.status_code == 200
        found = answered.json()["data"]
        assert found["answer"] == "It is approved for Protected data [1]."
        first = found["sources"][0]
        assert first["title"] == "Lumen Assistant" and first["href"].startswith("/systems/")
        assert first["cited"] is True and found["note"]

        admin.put("/api/v1/admin/assistant", json={"audience": "staff"})
        assert as_role(None).get("/api/v1/meta").json()["data"]["ask"] == "staff"
        assert member.post("/api/v1/ask", json=question).status_code == 403
        for role in ("reviewer", "auditor", "governance", "admin"):
            assert as_role(role).post("/api/v1/ask", json=question).status_code == 200, role

        app.state.assistant_ask = Model(
            assistant.AssistantError("The assistant could not be reached.")
        )  # type: ignore[attr-defined]
        failed = as_role("reviewer").post("/api/v1/ask", json=question)
        assert failed.status_code == 502 and "could not be reached" in failed.json()["detail"]
        log = as_role("auditor").get("/api/v1/assistant/exchanges").json()["data"]["exchanges"]
        assert log[0]["purpose"] == "ask" and log[0]["ok"] is False

        admin.put("/api/v1/admin/assistant", json={"enabled": False})
        assert as_role("governance").post("/api/v1/ask", json=question).status_code == 404
    finally:
        app.state.config = instance.config  # type: ignore[attr-defined]


def test_only_an_administrator_changes_the_switch(db: Database, people: People) -> None:
    with db.write(ME.actor) as session:
        with pytest.raises(PermissionDenied):
            ask.change(session, who(db, people, "governance"), {"enabled": True})
        with pytest.raises(Invalid) as bad:
            ask.change(session, who(db, people, "admin"), {"enabled": "yes", "audience": "x"})
        assert set(bad.value.errors) == {"enabled", "audience"}
        ask.change(session, who(db, people, "admin"), {"enabled": True, "audience": "staff"})
        assert ask.stored(session) == {"enabled": True, "audience": "staff"}
        assert ask.audience(session, AssistantConfig()) is None  # no assistant: nothing to turn on
        assert ask.audience(session, ON) == "staff"


def test_nothing_is_sent_that_the_person_may_not_see(
    db: Database, people: People, stock: Stock
) -> None:
    turn_on(db)
    # Restricted, and someone else's request not yet decided: never sent, even by reference.
    question = f"Tell me about {stock.secret}, {stock.pending}, the Sensitive pilot, and imaging."
    _found, model = asked(db, people, "member", question, LOOSE)
    sent = json.dumps(model.sources)
    assert "Sensitive pilot" not in sent and "Triage imaging requests" not in sent
    assert stock.secret not in sent and stock.pending not in sent
    _found, model = asked(db, people, "governance", question, LOOSE)
    assert "Sensitive pilot" in json.dumps(model.sources)  # governance reads everything

    # Another unit's approved use is seen in summary: its purpose, but nothing more.
    _found, model = asked(db, people, "member", "What about screening abstracts?", LOOSE)
    [screen] = [s for s in model.sources if s["ref"] == stock.cancer]
    assert screen["content"]["purpose"] == "Screening"
    assert "A person reads every result" not in model.saw[-1]  # its oversight is not shown
    assert "@" not in json.dumps(model.sources)  # nobody's email address


def test_records_above_the_data_class_limit_are_left_out_and_counted(
    db: Database, people: People, stock: Stock
) -> None:
    turn_on(db)
    governance = who(db, people, "governance")
    with db.write(governance.actor) as session:
        cancer = find(session, USE_CASE, stock.cancer)
        records.set_systems(session, governance, cancer, [stock.assistant])
    found, model = asked(db, people, "governance", "Screen abstracts with Lumen Assistant?", ON)
    sent = json.dumps(model.sources)
    assert "Screen abstracts" not in sent  # Protected data, and the limit is Internal
    assert found["left_out"] == model.payload["left_out"] == 1
    assert "Lumen Assistant" in sent  # the tool it uses is still there, without it
    found, model = asked(db, people, "governance", "Screen abstracts with Lumen Assistant?", LOOSE)
    assert "Screen abstracts" in json.dumps(model.sources) and found["left_out"] == 0


def test_policies_in_force_are_found_and_drafts_never_sent(db: Database, people: People) -> None:
    turn_on(db)
    ref = in_force(db, people)
    governance = who(db, people, "governance")
    with db.write(governance.actor) as session:
        policies.create(
            session, governance, {"title": "Quantum oracle rules", "body": "Never use the oracle."}
        )
    found, model = asked(db, people, "member", "What does our policy say about checking output?")
    kinds = [s["kind"] for s in found["sources"]]
    assert "Policy" in kinds and "Policies in force" in kinds
    [section] = [s for s in found["sources"] if s["kind"] == "Policy"]
    assert section["ref"] == ref and section["href"] == f"/policies/{ref}"
    assert "Check what a tool produces before use." in model.saw[-1]
    assert TEXT.split(".")[0] in model.saw[-1]
    _found, model = asked(db, people, "governance", "What are the quantum oracle rules?")
    assert "oracle" not in model.saw[-1].replace("What are the quantum oracle rules?", "")


def test_the_answer_is_plain_text_and_cites_only_what_was_sent(
    db: Database, people: People, stock: Stock
) -> None:
    turn_on(db)
    says = (
        "## Answer\n**Yes**, Lumen Assistant is approved [1]. See [the page](https://evil.example)"
        " or https://evil.example/x. Also [1, 2] and [99].\n* one point"
    )
    found, _model = asked(db, people, "member", "Is Lumen Assistant approved?", model=Model(says))
    answer = found["answer"]
    assert "evil" not in answer and "**" not in answer and "#" not in answer
    assert "[99]" not in answer and "[1][2]" in answer and "- one point" in answer
    assert [s["n"] for s in found["sources"] if s["cited"]] == [1, 2]
    failed, _model = asked(db, people, "member", "Is Lumen Assistant approved?", model=Model("  "))
    assert failed == {"failed": "The assistant gave no answer."}


def test_what_is_waiting_on_the_person_is_there_when_they_ask(
    db: Database, people: People, stock: Stock
) -> None:
    turn_on(db)
    found, model = asked(db, people, "member", "What is waiting on me?")
    kinds = [s["kind"] for s in found["sources"]]
    assert kinds[-3:] == ["Your work", "Your use cases", "How this program works"]
    assert "Draft methods sections" in model.saw[-1]  # a use case they are named on
    found, _model = asked(db, people, "member", "Is Lumen Assistant approved?")
    assert "Your work" not in [s["kind"] for s in found["sources"]]


def test_every_question_is_kept_and_a_person_may_ask_only_so_many(
    db: Database, people: People, stock: Stock, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn_on(db)
    monkeypatch.setattr(ask, "PER_HOUR", 3)
    for _ in range(3):
        asked(db, people, "member", "Is Lumen Assistant approved?")
    with pytest.raises(TooMany):
        asked(db, people, "member", "Is Lumen Assistant approved?")
    asked(db, people, "reviewer", "Is Lumen Assistant approved?")  # a limit for each person
    member = who(db, people, "member")
    with db.read() as session:
        kept = session.scalars(
            select(AssistantExchange).where(AssistantExchange.account_id == member.account_id)
        ).all()
        assert [row.purpose for row in kept] == ["ask"] * 3
        assert "Is Lumen Assistant approved?" in kept[0].prompt and kept[0].response
    with db.read() as session, pytest.raises(Invalid):
        ask.prepare(session, who(db, people, "reviewer"), ON, "x" * 501)
    with db.write(ME.actor) as session:
        settings.put(session, ask.SETTING, {"enabled": False})
    with db.read() as session, pytest.raises(NotFound):
        ask.prepare(session, who(db, people, "reviewer"), ON, "Is Lumen Assistant approved?")


# What the review of this wave found (spec/waves/wave-10.md), each fixed.


def test_a_use_seen_only_in_summary_is_left_out_without_being_counted(
    db: Database, people: People, stock: Stock
) -> None:
    turn_on(db)
    question = f"Tell me about {stock.cancer}, screening abstracts."
    found, model = asked(db, people, "member", question, ON)  # Protected, seen in summary
    assert found["left_out"] == 0 and stock.cancer not in json.dumps(model.sources)
    found, model = asked(db, people, "governance", question, ON)  # seen in full: counted
    assert found["left_out"] == 1 and stock.cancer not in json.dumps(model.sources)


def test_a_linked_use_seen_only_in_summary_does_not_show_its_data_class(
    as_role: Clients, db: Database, people: People, stock: Stock
) -> None:
    governance = who(db, people, "governance")
    with db.write(governance.actor) as session:
        records.set_systems(
            session, governance, find(session, USE_CASE, stock.cancer), [stock.assistant]
        )

    def linked(role: str) -> dict[str, Any]:
        seen = as_role(role).get(f"/api/v1/systems/{stock.assistant}").json()["data"]
        [link] = [i for i in seen["links"]["incoming"] if i["record"]["ref"] == stock.cancer]
        return dict(link["record"])

    assert linked("member")["data_class"] is None  # the member sees that use only in summary
    assert linked("governance")["data_class"] == "protected"
    turn_on(db)
    _found, model = asked(db, people, "member", "Is Lumen Assistant approved?", LOOSE)
    [tool] = [s for s in model.sources if s["ref"] == stock.assistant]
    [use] = [i["record"] for i in tool["content"]["links"]["incoming"]]
    assert use["ref"] == stock.cancer and "data_class" not in use


def test_the_persons_own_work_keeps_to_the_limit_and_to_what_they_may_see(
    db: Database, people: People, stock: Stock
) -> None:
    from govwren.db.models import RecordOwner
    from govwren.review import views

    turn_on(db)
    member = who(db, people, "member")
    with db.write(member.actor) as session:
        charts = records.create(session, member, USE_CASE, {
            "name": "Summarize oncology charts", "org_unit_id": people.units["HALE"],
            "data_class": "protected"})  # fmt: skip
        gone = records.create(session, member, USE_CASE, {
            "name": "A pilot taken away", "org_unit_id": people.units["HALE"]})  # fmt: skip
        charts.status = gone.status = "returned"  # each waits on its requester
        gone_id = gone.id
    with db.write(ME.actor) as session:
        session.get(type(gone), gone_id).restricted = True  # type: ignore[union-attr]
        for owner in session.scalars(
            select(RecordOwner).where(
                RecordOwner.record_type == "use_case", RecordOwner.record_id == gone_id
            )
        ):
            session.delete(owner)
    with db.read() as session:
        titles = [item["title"] for item in views.my_work(session, member)]
    assert "Answer a question: Summarize oncology charts" in titles  # it is theirs to see
    assert not any("taken away" in title for title in titles)  # they can no longer see it
    found, model = asked(db, people, "member", "What is waiting on me?", ON)
    assert "oncology" not in json.dumps(model.sources)  # Protected, above the limit
    assert found["left_out"] >= 1


def test_questions_waiting_at_once_count_against_the_limit(
    db: Database, people: People, stock: Stock, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn_on(db)
    member = who(db, people, "member")
    with ask.in_flight(member) as first, ask.in_flight(member) as second:
        assert (first, second) == (0, 1)
        with pytest.raises(TooMany), ask.in_flight(member):
            pass  # no more than two waiting at once
    monkeypatch.setattr(ask, "AT_ONCE", 10)
    monkeypatch.setattr(ask, "PER_HOUR", 2)
    # None kept yet, but two waiting make the limit.
    with ask.in_flight(member), ask.in_flight(member), pytest.raises(TooMany):
        asked(db, people, "member", "Is Lumen Assistant approved?")
    asked(db, people, "member", "Is Lumen Assistant approved?")  # none waiting now
    asked(db, people, "member", "Is Lumen Assistant approved?")
    with pytest.raises(TooMany):  # two kept make the limit
        asked(db, people, "member", "Is Lumen Assistant approved?")
