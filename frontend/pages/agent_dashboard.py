"""Support-agent dashboard: tickets, call notifications/logs, Resolve and Escalate.

Streamlit shows this as a page next to frontend/app.py:
    streamlit run frontend/app.py      ->  sidebar page "agent dashboard"

Uses its own session keys (agent_*), so a staff login never mixes with a customer login.
Staff endpoints used: POST /auth/agent-login, GET /api/tickets, GET /api/tickets/{id},
POST /api/tickets/{id}/escalate, POST /api/tickets/{id}/resolve,
POST /api/calls/notify, GET /api/calls/{id}/status, DELETE /api/tickets/{id}, POST /api/tickets/purge, GET /health.
"""
import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
PRIORITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ICON = {"LOW": "🟢", "MEDIUM": "🟡", "HIGH": "🟠", "CRITICAL": "🔴"}

st.set_page_config(page_title="Agent dashboard", page_icon="🎫", layout="wide")


def logout():
    for k in ("agent_token", "agent"):
        st.session_state[k] = None


def api(method: str, path: str, **kwargs):
    """Returns (ok, data_or_error_message)."""
    token = st.session_state.get("agent_token")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        resp = requests.request(method, f"{API_URL}{path}", headers=headers, timeout=30, **kwargs)
    except requests.ConnectionError:
        return False, f"Can't reach the server at {API_URL}. Is the backend running?"
    except requests.Timeout:
        return False, "The server took too long to respond."
    if resp.status_code == 401 and token:
        logout()
        return False, "Session expired. Please sign in again."
    try:
        data = resp.json()
    except ValueError:
        return False, f"Unexpected response ({resp.status_code})."
    if resp.ok:
        return True, data
    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, dict):
        return False, detail.get("message", "Something went wrong.")
    return False, "Please check your input and try again." if resp.status_code == 422 else "Something went wrong."


def flash(kind: str, payload):
    """Remember a result across the rerun that refreshes the ticket data."""
    st.session_state["flash"] = (kind, payload)


def show_flash():
    item = st.session_state.pop("flash", None)
    if not item:
        return
    kind, payload = item
    if kind == "error":
        st.error(payload)
    elif kind == "success":
        st.success(payload)
    else:
        show_decision(payload)


def sidebar_status():
    """Is the backend up, and are calls real, simulated or off? (credentials are not checked here)"""
    with st.sidebar:
        st.subheader("System check")
        try:
            h = requests.get(f"{API_URL}/health", timeout=5).json()
        except Exception:
            st.error("Backend not reachable. Is uvicorn running?")
            return
        calls = h.get("calls")
        if calls == "twilio":
            st.success("Calls: Twilio (real phone calls)")
        elif calls == "log":
            st.warning("Calls: simulated only (CALL_PROVIDER=log)")
        else:
            st.error("Calls: OFF. Check SUPPORT_PHONE and CALL_ENABLED in .env")
        st.caption(f"Voice: {h.get('voice')} · database: {h.get('database')}")
        st.caption("A call is only proven when its status reaches COMPLETED and your phone rang.")


def login_form():
    st.title("🎫 Support agent sign-in")
    with st.form("agent_login"):
        email = st.text_input("Agent email", value="agent@shopease.example")
        password = st.text_input("Password", type="password", value="agent12345")
        if st.form_submit_button("Sign in"):
            ok, data = api("POST", "/auth/agent-login", json={"email": email, "password": password})
            if ok:
                st.session_state.agent_token = data["access_token"]
                st.session_state.agent = {"id": data["agent_id"], "name": data["name"], "role": data["role"]}
                st.rerun()
            else:
                st.error(data)
    st.caption("Demo agent (seeded): agent@shopease.example / agent12345")


def show_decision(decision):
    """Result of an escalation / notify request (shape comes from the backend, so stay generic)."""
    if not isinstance(decision, dict):
        return
    text = decision.get("message") or decision.get("reason") or decision.get("status") or ""
    if decision.get("called") or decision.get("scheduled") or decision.get("ok"):
        st.success(text or "Call requested.")
    else:
        st.info(text or "No call was placed (rules, calling hours or recent call).")
    with st.expander("Details"):
        st.json(decision)


def ticket_panel(tid: str):
    ok, t = api("GET", f"/api/tickets/{tid}")
    if not ok:
        st.error(t)
        return
    head = f"{ICON.get(t.get('priority'), '')} **{t.get('ticket_id', tid)}** · {t.get('priority', '?')} · {t.get('status', '?')}"
    st.markdown(head)
    st.write(t.get("issue", ""))
    cols = st.columns(3)
    cols[0].caption(f"Category: {t.get('category') or '-'}")
    cols[1].caption(f"Order: {t.get('order_id') or '-'}")
    cols[2].caption(f"Calls so far: {t.get('escalation_count', 0)} · call status: {t.get('call_status') or '-'}")

    c1, c2, c3 = st.columns([2, 1, 1])
    new_priority = c1.selectbox("Raise priority to", ["(keep)"] + PRIORITIES, key=f"prio_{tid}")
    if c2.button("⬆ Escalate", key=f"esc_{tid}", use_container_width=True):
        body = {} if new_priority == "(keep)" else {"priority": new_priority}
        ok, data = api("POST", f"/api/tickets/{tid}/escalate", json=body)
        st.session_state["open_ticket"] = tid
        if not ok:
            st.error(data)
        else:
            flash("decision", data.get("call"))
            st.rerun()
    if c3.button("✅ Resolve", key=f"res_{tid}", use_container_width=True):
        ok, data = api("POST", f"/api/tickets/{tid}/resolve")
        if ok:
            flash("success", f"Ticket {tid} resolved.")
            st.rerun()
        else:
            st.error(data)

    force = st.checkbox("Call again even if a call was made recently", key=f"force_{tid}")
    if st.button("📞 Call support phone now", key=f"call_{tid}"):
        ok, data = api("POST", "/api/calls/notify", json={"ticket_id": tid, "force": force})
        st.session_state["open_ticket"] = tid
        if not ok:
            st.error(data)
        else:
            flash("decision", data)
            st.rerun()

    notes = t.get("notifications") or []
    st.markdown(f"**Call notifications ({len(notes)})**")
    for n in notes:
        cid = n.get("call_id") or n.get("id")
        label = f"{n.get('status') or n.get('call_status') or '?'} · attempt {n.get('attempt') or n.get('attempts') or '?'}"
        with st.expander(f"{cid} · {label}"):
            if n.get("last_error"):
                st.warning(f"Last error: {n['last_error']}")
            st.json(n)
            if cid and st.button("Refresh status + logs", key=f"st_{cid}"):
                ok, data = api("GET", f"/api/calls/{cid}/status")
                if not ok:
                    st.error(data)
                else:
                    st.json(data)
    with st.expander("All ticket fields"):
        st.json(t)

    st.divider()
    st.markdown("**Delete this ticket**")
    anyway = st.checkbox("Delete even if still open", key=f"anyway_{tid}")
    sure = st.checkbox("I understand this permanently removes the ticket and its call history", key=f"sure_{tid}")
    if st.button("🗑 Delete ticket", key=f"del_{tid}", disabled=not sure):
        ok, data = api("DELETE", f"/api/tickets/{tid}", params={"force": str(anyway).lower()})
        if ok:
            flash("success", f"Ticket {tid} deleted.")
            st.rerun()
        else:
            st.error(data)


def dashboard():
    agent = st.session_state.agent
    st.title("🎫 Support dashboard")
    top = st.columns([4, 1, 1])
    top[0].caption(f"Signed in as {agent['name']} ({agent['role']})")
    if top[1].button("Refresh", use_container_width=True):
        st.rerun()
    if top[2].button("Sign out", use_container_width=True):
        logout()
        st.rerun()

    show_flash()
    sidebar_status()

    with st.expander("🧹 Clean up old tickets"):
        days = st.number_input("Older than (days)", min_value=1, max_value=3650, value=30, step=1)
        include_open = st.checkbox("Also delete unresolved tickets (old test data)")
        sure_bulk = st.checkbox("I understand this permanently deletes tickets and their call history")
        if st.button("Delete old tickets", disabled=not sure_bulk):
            ok, data = api("POST", "/api/tickets/purge",
                           json={"older_than_days": int(days), "include_open": include_open})
            if ok:
                flash("success", f"Deleted {data.get('deleted', 0)} ticket(s).")
                st.rerun()
            else:
                st.error(data)

    ok, tickets = api("GET", "/api/tickets")
    if not ok:
        st.error(tickets)
        return

    statuses = sorted({t.get("status") for t in tickets if t.get("status")})
    f1, f2 = st.columns(2)
    chosen_status = f1.multiselect("Status", statuses, default=[s for s in statuses if s != "RESOLVED"] or statuses)
    chosen_prio = f2.multiselect("Priority", PRIORITIES, default=PRIORITIES)
    shown = [t for t in tickets
             if (not chosen_status or t.get("status") in chosen_status)
             and (t.get("priority") in chosen_prio or not t.get("priority"))]
    order = {p: i for i, p in enumerate(reversed(PRIORITIES))}
    shown.sort(key=lambda t: order.get(t.get("priority"), 9))

    st.write(f"Showing {len(shown)} of {len(tickets)} tickets")
    if not shown:
        st.info("No tickets match.")
        return
    for t in shown:
        tid = t.get("ticket_id")
        title = f"{ICON.get(t.get('priority'), '')} {tid} · {t.get('priority', '?')} · {t.get('status', '?')} — {(t.get('issue') or '')[:70]}"
        with st.expander(title, expanded=(tid == st.session_state.get("open_ticket"))):
            ticket_panel(tid)


if st.session_state.get("agent_token") and st.session_state.get("agent"):
    dashboard()
else:
    login_form()
