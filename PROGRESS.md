# Progress: Voice (TTS) + Ticket-calling feature (spec: "FEATURE ENHANCEMENT: TTS and AUTOMATED TICKET ESCALATION CALLING")

Base project: the customer-support chatbot (110 tests passed on the user's PC before this work).
User constraint: everything must be FREE -> Edge TTS (free) and a simulated "log" call provider by default; Twilio is optional.

## DONE (written, compiled, static-checked; NOT yet run with real dependencies)
- config.py: all new settings (tts_*, support_phone, call_*, smtp_*, admin_api_key, seed_agent_*)
- security.py: JWT now has a role claim; decode_token(); staff tokens never act as customers
- database/models.py: SupportTicket extra columns (category, call_status, escalation_count, ...), new tables
  SupportAgent, CallNotification, CallLog, AudioFile
- database/connection.py: _add_missing_columns() upgrades an existing support.db in place
- database/seed.py: seeds agent AGT001 (agent@shopease.example / agent12345), also on old databases
- database/crud.py: ticket/agent/notification helpers
- services/ticket_classifier.py + call_script.py (pure Python, 16 classifier cases verified)
- services/tts_service.py (provider abstraction, private expiring audio), ticket_service.py, call_service.py
  (rules, calling hours, idempotency, retries, fallback, log/twilio providers, webhook signature), support_service.py (thin wrapper)
- api/voice.py, tickets.py, calls.py, deps.py (RBAC), auth.py (/auth/agent-login), main.py (routers registered)
- tools/ticket_tools.py (classify_ticket_priority, generate_ticket_summary, create_support_ticket,
  initiate_support_call, check_call_status), tools/voice_tools.py (generate_speech); registered in customer_agent.py
- agents/rule_based_agent.py: tickets for missing order, serious payment, fraud, complaint
- requirements.txt (+edge-tts), .env.example (new sections)

## TODO (in this order)
1. frontend/app.py: voice controls. Plan: sidebar toggles (Voice on/off, Mute, voice choice); per-assistant-message
   player via st.components.v1.html (play/pause/replay/mute, base64 mp3, autoplay newest) with browser
   speechSynthesis fallback when /api/voice/synthesize returns success=false; show text first, then generate audio.
2. frontend/pages/agent_dashboard.py: staff login (/auth/agent-login), ticket list/filter, ticket details with
   call notifications + logs, Resolve and Escalate buttons.
3. tests: update tests/conftest.py env (SUPPORT_PHONE=+919876543210, CALL_PROVIDER=log, CALL_BACKGROUND=false,
   CALL_RETRY_INTERVAL_SECONDS=0, CALL_HOURS_START=CALL_HOURS_END=00:00, AUDIO_DIR=temp, ADMIN_API_KEY, TWILIO_AUTH_TOKEN, PUBLIC_BASE_URL=http://testserver);
   new tests for the 10 spec scenarios, TTS (fake provider via tts_service.set_provider), classifier, call_script,
   calls (FakeProvider via call_service.set_provider), webhook signature, RBAC.
4. README section + docs for new endpoints; run `pytest -q` on the user's PC and fix whatever fails (first real run!).

## How to continue in a new chat
Attach this zip and say: "Continue from PROGRESS.md". Then run: pip install -r requirements.txt, pytest -q.
