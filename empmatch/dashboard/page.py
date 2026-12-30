"""What each side sees. The desk does the work, this only draws it."""
import os
import pandas as pd
import streamlit as st
from .. import settings as s
from .desk import Desk

TITLES = {"company": "Company", "exchange": "Exchange"}
ICONS = {"company": ":material/apartment:", "exchange": ":material/account_balance:"}
LEADS = {"company": "Find out which of your employees have an account at the exchange, without showing anyone your list.",
         "exchange": "Answer a company's check without showing anyone your users."}
OWN = {"company": "employee list", "exchange": "user list"}
STEPS = {"company": ["Load your list", "Ask the exchange", "Lock and compare", "See your matches"],
         "exchange": ["Load your list", "Answer the request", "Lock and compare", "Finished"]}
FINISHED = ("RESULT_READY", "DONE")
MOVES = [("A1", "Company → Exchange", "Employee list with the company's lock"),
         ("A2", "Exchange → Hub", "Employee list with both locks"),
         ("B1", "Exchange → Company", "User list with the exchange's lock"),
         ("B2", "Company → Hub", "User list with both locks"),
         ("RS", "Hub → Company", "The matches, as random references")]


@st.cache_resource(show_spinner=False)
def get_desk(role): return Desk(role)


@st.fragment(run_every=0.5)
def redraw_when_changed(desk, seen):
    if desk.version != seen: st.rerun()


def show():
    role = os.environ["EMPMATCH_ROLE"]
    st.set_page_config(page_title=f"{TITLES[role]} | Employee match", page_icon=ICONS[role])
    desk = get_desk(role)
    seen = desk.version
    moved = set(k for k, _, _ in MOVES) if desk.state in FINISHED else desk.arrived

    header(desk)
    list_card(desk)
    company_card(desk) if role == "company" else exchange_card(desk)
    if role == "company" and desk.matches is not None: matches_card(desk)
    if desk.run_id and desk.state not in ("REJECTED", "FAILED"): flow(desk, moved)
    if desk.sent: sent_card(desk)
    if desk.answered: look_up_card(desk)
    redraw_when_changed(desk, seen)


# ---------- top of the page ----------

def header(desk):
    st.title(TITLES[desk.role], icon=ICONS[desk.role])
    st.markdown(LEADS[desk.role])
    finished = desk.matches is not None if desk.role == "company" else desk.state in FINISHED
    if desk.requests and not desk.busy: finished = False          # there is a new one to answer
    at = 0 if not desk.party else 4 if finished else 1 if desk.requests and not desk.busy else 2 if desk.state == "ACCEPTED" or desk.state in FINISHED else 1
    with st.container(horizontal=True, gap="small"):
        for i, name in enumerate(STEPS[desk.role]):
            icon = "check_circle" if i < at else "arrow_circle_right" if i == at else "radio_button_unchecked"
            st.badge(f"{i + 1}. {name}", icon=f":material/{icon}:", color="green" if i < at else "primary" if i == at else "gray")
    if desk.hub_problem: st.warning(desk.hub_problem, title="Not connected to the hub", icon=":material/cloud_off:")


# ---------- the list ----------

def take_upload(desk):
    file = st.session_state.upload
    if file: desk.load(file.name, file.getvalue())


def list_card(desk):
    own = OWN[desk.role]
    with st.card(f"Your {own}", icon=":material/table_view:", caption="It stays on this computer. Only locked values made from it are sent."):
        st.file_uploader(f"Upload your {own} (CSV)", type="csv", key="upload", on_change=take_upload, args=(desk,), disabled=desk.busy,
                         help="Columns: record_id, first_name, last_name, phone_1, phone_2, address1_line1, address1_line2, address1_zip")
        if desk.sample and not desk.party:
            st.button("Use the made-up list", key="sample", icon=":material/science:", on_click=desk.load_sample)
        if desk.list_problem: st.error(desk.list_problem, title="This file can't be used", icon=":material/error:")
        if desk.party:
            st.markdown(f":material/check_circle: **{desk.file_name}** is ready, with **{len(desk.party.people):,}** people.")
            with st.expander("Look at the first 100 rows"):
                st.dataframe(desk.table.head(100), hide_index=True, alt=f"First rows of your {own}")


# ---------- the handshake ----------

def show_problem(desk):
    if desk.problem.startswith("You "): st.info(desk.problem, title="No check was made", icon=":material/block:")
    else: st.error(desk.problem, title="No check was made", icon=":material/error:")


def company_card(desk):
    with st.card("Ask the exchange", icon=":material/handshake:",
                 caption="It sees how many employees you have and why you ask. It never sees who they are."):
        if not desk.party: return st.caption("Load your list first.")
        if desk.state == "REQUESTED":
            st.info("The exchange has your request. Matching starts when it accepts.", title="Waiting for an answer", icon=":material/hourglass_top:")
            return st.button("Withdraw the request", key="withdraw", on_click=desk.withdraw)
        if desk.busy:
            return st.info("The matches will appear here when it's done.", title="The exchange accepted. Matching now." if desk.state else "Sending your request",
                           icon=":material/sync:")
        if desk.problem: show_problem(desk)
        if desk.matches is not None: st.success("The exchange accepted and the check is finished.", icon=":material/check_circle:")
        if len(desk.party.people) < s.MIN_ROSTER:
            st.warning(f"Your list has under {s.MIN_ROSTER} people, so the exchange will refuse it.", icon=":material/warning:")
        st.button("Ask again" if desk.matches is not None or desk.problem else "Ask for a check", key="ask", type="primary",
                  icon=":material/send:", on_click=desk.ask, disabled=bool(desk.hub_problem))


def exchange_card(desk):
    with st.card("Requests", icon=":material/handshake:", caption="Nothing is compared unless you accept."):
        if desk.busy: return st.info("Your list is being locked and sent.", title="Working on it", icon=":material/sync:")
        if desk.problem: show_problem(desk)
        if desk.state == "ACCEPTED": st.info("Your part is done. The hub is comparing the locked lists.", icon=":material/sync:")
        if desk.state in FINISHED:
            st.success("The company has its matches. You aren't told who matched, or how many.", title="Finished", icon=":material/check_circle:")
        if not desk.requests: return st.caption("No request is waiting. This page updates by itself.")
        request = desk.requests[0]
        if not desk.party: return st.info("Load your user list to answer it.", title="A company is waiting", icon=":material/notifications:")
        st.table({"Employees on their list": f"{request['roster_count']:,}", "Why they ask": request["purpose"].replace("_", " ").capitalize(),
                  "Their statement": request["attestation"], "Signed by": "The company, and the signature is valid"},
                 border="horizontal", alt="What the company tells you about its request")
        refuse = desk.party.policy(request)
        if refuse: st.warning(desk.explain(refuse), title="Your rules don't allow this request", icon=":material/gpp_bad:")
        with st.container(horizontal=True):
            st.button("Accept and match", key="accept", type="primary", icon=":material/check:", on_click=desk.reply, args=(request, True), disabled=bool(refuse))
            st.button("Decline", key="decline", icon=":material/close:", on_click=desk.reply, args=(request, False))


# ---------- where the data is ----------

def flow(desk, moved):
    done = desk.state in FINISHED
    readable, locked, both = ":material/lock_open:", ":material/lock:", ":material/enhanced_encryption:"
    company, hub, exchange = [f"{readable} Employee list"], [], [f"{readable} User list"]
    if done:
        company.append(":material/task_alt: The matches")
        hub.append(":material/delete: Nothing, the lists are deleted")
        exchange.append(":material/key: Which user each reference is")
    else:
        if "A1" in moved: exchange.append(f"{locked} Employee list, one lock")
        if "B1" in moved: company.append(f"{locked} User list, one lock")
        if "A2" in moved: hub.append(f"{both} Employee list, two locks")
        if "B2" in moved: hub.append(f"{both} User list, two locks")
        if not hub: hub.append("Nothing yet")

    st.subheader("Where the data is", icon=":material/route:")
    st.caption(f"{readable} can be read   {locked} locked by the other side   {both} locked by both sides")
    cards = [("company", "Company", company, "Reads only its own list"), ("hub", "Hub", hub, "Reads neither list"),
             ("exchange", "Exchange", exchange, "Reads only its own list")]
    for column, (role, name, holds, note) in zip(st.columns(3), cards):
        with column.card(name + (" (you)" if role == desk.role else ""), icon=ICONS.get(role, ":material/dns:"), caption=note):
            for line in holds: st.markdown(line)

    current = next((k for k, _, _ in MOVES if k not in moved), None) if desk.state == "ACCEPTED" else None
    with st.container(border=True, gap="xsmall"):
        for i, (kind, way, what) in enumerate(MOVES, 1):
            icon, note = (":green[:material/check_circle:]", "") if kind in moved else \
                         (":primary[:material/sync:]", " *(now)*") if kind == current else (":gray[:material/radio_button_unchecked:]", "")
            st.markdown(f"{icon} {i}. **{way}**: {what}{note}")
    if desk.stats:
        st.caption(f"The hub compared {desk.stats['company_clues']:,} locked values with {desk.stats['exchange_clues']:,} "
                   f"and found {desk.stats['matching_clues']:,} that are equal. Both numbers include fakes that hide the real sizes.")


def sent_card(desk):
    other = "exchange" if desk.role == "company" else "company"
    with st.card("What left this computer", icon=":material/visibility:",
                 caption=f"Three real examples from your list, and what the {other} received for them."):
        st.dataframe(pd.DataFrame(desk.sent), hide_index=True, alt="Three of your people next to the locked values sent for them")
        st.caption("The lock is a new secret key for every check, so the same person gives a different value each time.")


# ---------- the result ----------

def matches_card(desk):
    likely = sum(m["level"] == "LIKELY" for m in desk.matches)
    with st.card("Your matches", icon=":material/person_search:", caption="Employees who seem to have an account at the exchange."):
        for column, name, value in zip(st.columns(3), ("Employees checked", "Likely matches", "To review"),
                                       (len(desk.party.people), likely, len(desk.matches) - likely)):
            column.metric(name, f"{value:,}", border=True)
        if not desk.matches: return st.info("Nobody on your list matched.", icon=":material/info:")
        found = pd.DataFrame([{"Match": m["level"].capitalize(), "Why": m["evidence"].capitalize(), "Reference": m["reference"]} for m in desk.matches])
        table = pd.concat([found, desk.records(m["employee_id"] for m in desk.matches)], axis=1)
        table.insert(0, "Name", table["first_name"] + " " + table["last_name"])
        st.dataframe(table.drop(columns=["first_name", "last_name"]), hide_index=True, column_config={"Name": st.column_config.TextColumn(pinned=True)},
                     alt="Your employees who matched, with the reason and the exchange's reference")
        st.caption("A match is a reason to look, not proof. The reference stands for an account, and only the exchange can say whose it is.")
        st.download_button("Download the matches", table.to_csv(index=False).encode("utf-8-sig"), "matches.csv", "text/csv", key="download", on_click="ignore",
                           icon=":material/download:")


def look_up_card(desk):
    with st.card("Look up a reference", icon=":material/key:",
                 caption="If the company asks about a match, it sends you the reference. Only you can see whose account it is."):
        reference = st.text_input("Reference from the company", key="reference", placeholder="For example a91f03c2b7d4e865")
        if reference:
            user = desk.look_up(reference)
            if user is None: st.warning("That reference isn't from a check you answered with this list.", icon=":material/search_off:")
            else: st.dataframe(user, hide_index=True, alt="The user this reference stands for")
