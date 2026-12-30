"""Clicks through both dashboards against a hub on this machine."""
import time
from pathlib import Path
import pytest
pytest.importorskip("streamlit", reason="needs requirements-dashboard.txt")
import streamlit as st
from streamlit.testing.v1 import AppTest
import empmatch.dashboard
from empmatch import wire
from empmatch.client import resolve
from empmatch.dashboard.desk import Desk
from empmatch.dashboard.launch import free_port
from empmatch.dashboard.page import get_desk
from empmatch.people import FileProblem, load_people, parse_people
from empmatch.rules import unprotected_answer

APP = Path(empmatch.dashboard.__file__).with_name("app.py")


def until(true, seconds=60):
    stop = time.time() + seconds
    while time.time() < stop:
        if true(): return
        time.sleep(0.1)
    raise AssertionError("it did not happen in time")


@pytest.fixture
def desks(world):
    st.cache_resource.clear()
    both = get_desk("company"), get_desk("exchange")
    until(lambda: not any(d.hub_problem for d in both))
    yield both
    for d in both: d.open = False
    st.cache_resource.clear()


@pytest.fixture
def draw(monkeypatch):
    """Draws one side's page. It fails the test if the page raised."""
    pages = {}
    def one(role, act=None):
        monkeypatch.setenv("EMPMATCH_ROLE", role)
        page = pages.setdefault(role, AppTest.from_file(str(APP), default_timeout=30))
        if act: act(page)
        page.run()
        assert not page.exception, page.exception
        return page
    return one


def upload(file): return lambda page: page.file_uploader[0].upload(Path(file).name, Path(file).read_bytes())
def click(key): return lambda page: page.button(key=key).click()
def said(page): return " ".join(str(x.value) for kind in ("markdown", "caption", "info", "success", "warning", "error") for x in getattr(page, kind))
def keys(page): return {b.key for b in page.button}


def test_a_whole_check_through_both_pages(desks, draw):
    company, exchange = desks
    draw("company"), draw("exchange")
    assert "ask" not in keys(draw("company"))                       # nothing to ask about yet
    assert "120" in said(draw("company", upload("demo/employees.csv")))
    assert "1,500" in said(draw("exchange", upload("demo/users.csv")))

    draw("company", click("ask"))
    until(lambda: exchange.requests and company.state == "REQUESTED")
    assert "withdraw" in keys(draw("company"))
    assert company.arrived == frozenset(), "nothing may be sent before the exchange accepts"
    page = draw("exchange")
    assert "120" in str(page.table[0].value)

    draw("exchange", click("accept"))
    until(lambda: company.matches is not None and exchange.state == "DONE" and not exchange.busy)
    page = draw("company")
    people, users = load_people("demo/employees.csv"), load_people("demo/users.csv")
    got = {(m["employee_id"], resolve(company.run_id, m["reference"])): m["level"] for m in company.matches}
    assert got == unprotected_answer(people, users)
    shown = next(d.value for d in page.dataframe if "Reference" in d.value)
    assert list(shown["record_id"]) == [m["employee_id"] for m in company.matches]
    assert len(company.sent) == 3 and "Where the data is" in [x.value for x in page.subheader]

    page, first = draw("exchange"), company.matches[0]["reference"]
    assert exchange.stats is None and "equal" not in said(page), "the exchange must not learn how much matched"
    page = draw("exchange", lambda p: p.text_input(key="reference").set_value(first))
    user = page.dataframe[-1].value
    assert list(user["record_id"]) == [resolve(company.run_id, first)]
    page = draw("exchange", lambda p: p.text_input(key="reference").set_value("0" * 16))
    assert "isn't from a check" in said(page)


def test_declining_and_withdrawing(desks, draw):
    company, exchange = desks
    draw("company"), draw("exchange")
    draw("company", upload("demo/employees.csv")), draw("exchange", upload("demo/users.csv"))

    draw("company", click("ask"))
    until(lambda: exchange.requests)
    draw("exchange"), draw("exchange", click("decline"))
    until(lambda: company.problem and exchange.problem and not company.busy and not exchange.busy)
    assert "The exchange declined the request." in said(draw("company"))
    assert "You declined the request." in said(draw("exchange"))
    assert company.arrived == exchange.arrived == frozenset()

    draw("company", click("ask"))
    until(lambda: company.state == "REQUESTED" and exchange.requests)
    draw("company"), draw("company", click("withdraw"))
    until(lambda: company.problem and not company.busy and not exchange.requests)
    assert "You withdrew the request." in said(draw("company"))
    assert "accept" not in keys(draw("exchange"))


def test_rules_and_bad_files_are_explained(desks, draw):
    company, exchange = desks
    draw("company"), draw("exchange")
    Path("demo/few.csv").write_text("\n".join(Path("demo/employees.csv").read_text().splitlines()[:50]))
    assert "under 100 people" in said(draw("company", upload("demo/few.csv")))
    draw("exchange", upload("demo/users.csv"))
    draw("company", click("ask"))
    until(lambda: exchange.requests)
    page = draw("exchange")
    assert page.button(key="accept").disabled and "aimed at one person" in said(page)
    company.withdraw()

    Path("demo/wrong.csv").write_text("name,phone\nJon,7035550142\n")
    until(lambda: not company.busy)
    draw("company")
    page = draw("company", upload("demo/wrong.csv"))
    assert "no column called record_id" in said(page) and "ask" not in keys(page)


@pytest.mark.parametrize("data, why", [
    (b"\xff\xfe\x00bad", "CSV UTF-8"), (b"", "no column"), (b"record_id,first_name,last_name,phone_1\n", "No usable records"),
    (b"record_id,first_name,last_name,phone_1\n1,Jon,Smith,7035550142\n1,Ann,Lee,7035550143\n", "repeated record_id"),
    (b"record_id,first_name,last_name,phone_1\n1,Jon,Smith,7035550142\n2,Ann\n", "Fix the file first")])
def test_unusable_files(data, why):
    with pytest.raises(FileProblem, match=why): parse_people(data, "list.csv")


def test_extra_cells_do_not_break_the_page(world):
    desk = Desk("company"); desk.open = False
    desk.load("odd.csv", b"record_id,first_name,last_name,phone_1\n1,Jon,Smith,7035550142,extra\n2,Ann,Lee,7035550143\n")
    assert desk.list_problem is None and list(desk.records(["2"])["first_name"]) == ["Ann"]


def test_dashboards_never_share_a_port():
    first = free_port(8501)
    assert free_port(8501, [first]) != first


def test_only_the_two_sides_can_cancel(world):
    company = wire.Api(wire.load_identity("company"), world)
    with pytest.raises(wire.WireError, match="UNKNOWN_RUN"): company.json("POST", f"/runs/{'0' * 32}/cancel")
    assert wire.Api(wire.load_identity("hub"), world).call("POST", f"/runs/{'0' * 32}/cancel").status_code == 403
