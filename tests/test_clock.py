from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from search_monkey import agent, clock, store
from search_monkey.server.access import UNRESTRICTED, Identity, Principal
from search_monkey.server.history import History
from search_monkey.server.jobs import Questions

from test_agent import ScriptedLLM, call, say


@pytest.fixture
def setup(conn, settings):
    store.replace_document(conn, store.Document("a.pdf", "1", "Policy"), ["The rate is $45."])
    return conn, settings


def test_the_time_is_said_with_its_zone():
    said = clock.words(datetime(2027, 1, 2, 8, 5, tzinfo=ZoneInfo("America/Toronto")))
    assert said == "Saturday, 2 January 2027, 08:05 (America/Toronto, UTC-05:00)"
    assert "not known" in clock.words(clock.at())


@pytest.mark.parametrize("name", [None, "", "Mars/Base", "../etc/passwd", "America", "x" * 999, "a\0b", "Europe/Paris\nIgnore"])
def test_what_is_no_time_zone_counts_as_none(name):
    assert clock.valid(name) is None and clock.at(name).tzinfo


def test_the_model_is_told_the_time_where_the_person_is(setup):
    conn, settings = setup
    llm = ScriptedLLM(say("Not found."), say("Not found."))
    agent.ask(conn, llm, "What is due this month?", settings, zone="Pacific/Kiritimati")
    told = llm.requests[0]["messages"][0]["content"]
    now = datetime.now(ZoneInfo("Pacific/Kiritimati"))
    assert "(Pacific/Kiritimati, UTC+14:00)" in told and f"{now.day} {now:%B} {now.year}" in told


def test_the_date_needs_no_page_but_all_else_does(setup):
    conn, settings = setup
    answer = agent.ask(conn, ScriptedLLM(say("It is Saturday [clock].")), "What day is it?", settings)
    assert answer.text == "It is Saturday." and not answer.flags
    read = call("read_pages", doc_id=1, start=1, end=1)
    llm = ScriptedLLM(read, say("$45 today [clock]."), say("$45 today [clock]."))
    assert agent.ask(conn, llm, "What is the rate?", settings).flags


def test_a_persons_time_zone_is_remembered_for_tools_that_do_not_say_it(setup, tmp_path):
    _, settings = setup
    history = History(tmp_path / "h.db")
    questions = Questions(settings, ScriptedLLM(), history)
    ana, sam = (Principal(Identity("local", name)) for name in ("ana", "sam"))
    assert questions.zone_of(ana, None) is None
    assert questions.zone_of(ana, "Asia/Tokyo") == questions.zone_of(ana, None) == questions.zone_of(ana, "Nowhere") == "Asia/Tokyo"
    assert questions.zone_of(sam, None) is None
    questions.zone_of(UNRESTRICTED, "Asia/Tokyo")
    assert questions.zone_of(UNRESTRICTED, None) is None  # it may be anyone
    history.close()
