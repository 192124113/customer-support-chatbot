"""Streamlit chat UI for the support bot.

    streamlit run frontend/app.py
"""
import os
from datetime import datetime

import requests
import streamlit as st

from voice_player import prefetch_voice, render_voice_player, sidebar_controls

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")

st.set_page_config(page_title="ShopEase Support", page_icon="💬", layout="wide")

st.markdown(
    """
    <style>
      .block-container {padding-top: 1.5rem; max-width: 1100px;}
      .status-pill {display:inline-block; padding:2px 12px; border-radius:999px;
                    background:#e8f0fe; color:#1a56db; font-weight:600; font-size:0.85rem;}
      .status-pill.late {background:#fde8e8; color:#c81e1e;}
      .status-pill.done {background:#def7ec; color:#046c4e;}
      .ticket-box {border:1px solid #f3d27a; background:#fffbea; border-radius:10px; padding:10px 14px;}
    </style>
    """,
    unsafe_allow_html=True,
)

STAGES = {"PAYMENT_PENDING": 0.05, "PLACED": 0.15, "PROCESSING": 0.3, "SHIPPED": 0.5,
          "IN_TRANSIT": 0.65, "OUT_FOR_DELIVERY": 0.85, "DELIVERED": 1.0}
WELCOME = ("Hi! I'm your ShopEase support assistant. I can track orders, check payments, help with "
           "cancellations, returns and refunds, and answer questions about our policies. How can I help?")


# --- state -------------------------------------------------------------------------
def init_state():
    defaults = {
        "token": None, "customer": None, "conversation_id": None,
        "messages": [{"role": "assistant", "content": WELCOME}],
        "tracking": None, "ticket": None, "pending": None, "queued": None, "notice": None,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def reset_chat():
    st.session_state.update(
        conversation_id=None, messages=[{"role": "assistant", "content": WELCOME}],
        tracking=None, ticket=None, pending=None,
    )


def logout():
    reset_chat()
    st.session_state.update(token=None, customer=None)


# --- API helper ----------------------------------------------------------------------
def api(method: str, path: str, **kwargs):
    """Returns (ok, data_or_error_message)."""
    headers = {"Authorization": f"Bearer {st.session_state.token}"} if st.session_state.token else {}
    try:
        resp = requests.request(method, f"{API_URL}{path}", headers=headers, timeout=45, **kwargs)
    except requests.ConnectionError:
        return False, f"Can't reach the support server at {API_URL}. Is the backend running?"
    except requests.Timeout:
        return False, "The server took too long to respond. Please try again."
    if resp.status_code == 401 and st.session_state.token:
        logout()
        return False, "Your session expired. Please sign in again."
    if resp.status_code == 204:
        return True, None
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


# --- sidebar ---------------------------------------------------------------------------
def render_login():
    st.sidebar.header("Sign in")
    with st.sidebar.form("login"):
        email = st.text_input("Email", value="priya@example.com")
        password = st.text_input("Password", type="password", value="password123")
        if st.form_submit_button("Sign in", use_container_width=True):
            ok, data = api("POST", "/auth/login", json={"email": email, "password": password})
            if ok:
                st.session_state.token = data["access_token"]
                st.session_state.customer = {"id": data["customer_id"], "name": data["name"]}
                reset_chat()
                st.rerun()
            else:
                st.sidebar.error(data)
    st.sidebar.caption("Demo accounts: priya@example.com or rahul@example.com, password: password123")


def render_tracking_card(t: dict):
    status = t["order_status"]
    cls = "late" if t.get("is_delayed") else ("done" if status == "DELIVERED" else "")
    label = "Delayed" if t.get("is_delayed") else t["order_status_label"].capitalize()
    st.markdown(f"**{t['order_id']}** &nbsp; <span class='status-pill {cls}'>{label}</span>",
                unsafe_allow_html=True)
    st.progress(STAGES.get(status, 0.0))
    if t.get("eta_text"):
        st.write(f"🕒 Estimated delivery: **{t['eta_text']}**")
    if t.get("delay_reason"):
        st.warning(t["delay_reason"])
    if t.get("carrier"):
        st.caption(f"{t['carrier']} · {t['tracking_number']}")
    if t.get("note"):
        st.caption(t["note"])
    for ev in reversed(t.get("events", [])[-5:]):
        when = datetime.fromisoformat(ev["timestamp"]).strftime("%d %b %H:%M UTC")
        st.markdown(f"- **{ev['description']}** · {ev['location']}  \n  <small>{when}</small>",
                    unsafe_allow_html=True)


def render_sidebar():
    if not st.session_state.token:
        render_login()
        return
    st.sidebar.success(f"Signed in as {st.session_state.customer['name']}")
    sidebar_controls()

    st.sidebar.subheader("Track an order")
    oid = st.sidebar.text_input("Order ID", placeholder="ORD1001", key="order_input")
    if st.sidebar.button("Track", use_container_width=True) and oid:
        ok, data = api("GET", f"/orders/{oid.strip()}/tracking")
        if ok:
            st.session_state.tracking = data
        else:
            st.session_state.tracking = None
            st.sidebar.error(data)

    if st.session_state.tracking:
        with st.sidebar.container(border=True):
            render_tracking_card(st.session_state.tracking)

    if st.session_state.ticket:
        t = st.session_state.ticket
        st.sidebar.markdown(
            f"<div class='ticket-box'>🎫 <b>Ticket {t['ticket_id']}</b><br>"
            f"Priority: {t['priority']} · Status: {t['status']}<br>"
            f"<small>{t['message']}</small></div>", unsafe_allow_html=True)

    ok, tickets = api("GET", "/support/tickets")
    if ok and tickets:
        with st.sidebar.expander(f"My tickets ({len(tickets)})"):
            for t in tickets:
                st.write(f"**{t['ticket_id']}** · {t['priority']} · {t['status']}")
                st.caption(t["issue"])

    st.sidebar.divider()
    col1, col2 = st.sidebar.columns(2)
    if col1.button("🗑 Clear chat", use_container_width=True):
        if st.session_state.conversation_id:
            api("DELETE", f"/chat/{st.session_state.conversation_id}")
        reset_chat()
        st.rerun()
    if col2.button("Sign out", use_container_width=True):
        logout()
        st.rerun()


# --- chat --------------------------------------------------------------------------------
def send(prompt: str):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.write(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Typing..."):
            payload = {"message": prompt, "conversation_id": st.session_state.conversation_id}
            order_hint = (st.session_state.get("order_input") or "").strip()
            if order_hint:
                payload["order_id"] = order_hint
            ok, data = api("POST", "/chat", json=payload)
            if ok:
                # Make the voice now, while "Typing..." is showing, so the audio is ready
                # the moment the reply text appears (no lag between text and voice).
                prefetch_voice(data["reply"], api_url=API_URL, token=st.session_state.token,
                               settings=sidebar_controls_state())
    if not ok:
        st.session_state.messages.append({"role": "assistant", "content": f"⚠️ {data}"})
        return
    st.session_state.conversation_id = data["conversation_id"]
    st.session_state.messages.append({"role": "assistant", "content": data["reply"]})
    st.session_state.autoplay_idx = len(st.session_state.messages) - 1
    st.session_state.pending = data.get("pending_confirmation")
    if data.get("tracking"):
        st.session_state.tracking = data["tracking"]
    if data.get("ticket"):
        st.session_state.ticket = data["ticket"]


def sidebar_controls_state() -> dict:
    """Current voice settings (the widgets themselves live in the sidebar)."""
    from voice_player import VOICES
    ss = st.session_state
    return {"enabled": ss.get("voice_enabled", True), "muted": ss.get("voice_muted", False),
            "voice": VOICES.get(ss.get("voice_name"), "en-IN-NeerjaNeural")}


def render_chat():
    st.title("💬 ShopEase Support")
    if not st.session_state.token:
        st.info("Sign in from the sidebar to start chatting.")
        return

    voice = sidebar_controls_state()
    autoplay_idx = st.session_state.pop("autoplay_idx", None)
    for i, m in enumerate(st.session_state.messages):
        with st.chat_message(m["role"]):
            st.write(m["content"])  # text first, audio after
            if m["role"] == "assistant" and i > 0 and not m["content"].startswith("⚠️"):
                render_voice_player(m["content"], api_url=API_URL, token=st.session_state.token,
                                    settings=voice, msg_id=f"m{i}", autoplay=(i == autoplay_idx))

    if st.session_state.pending:
        st.warning(f"Waiting for your confirmation: {st.session_state.pending['description']}")
        c1, c2, _ = st.columns([1, 1, 4])
        if c1.button("✅ Yes, confirm"):
            st.session_state.queued = "Yes"
        if c2.button("❌ No"):
            st.session_state.queued = "No"

    prompt = st.chat_input("Type your message...") or st.session_state.pop("queued", None)
    if prompt:
        send(prompt)
        st.rerun()


init_state()
render_sidebar()
render_chat()
