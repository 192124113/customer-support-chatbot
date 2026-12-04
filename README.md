# AI Customer Support Chatbot (RAG + LangChain + FastAPI)

A support assistant ("Sia") for a demo store, ShopEase. It tracks orders, checks payments, handles
cancellations/returns/refunds (always with explicit confirmation), answers policy questions via RAG,
and escalates to a human by creating a support ticket.

## Quick start

```bash
python3 -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env  (optional: add OPENAI_API_KEY for the LLM agent)
pytest -q                     # run the tests
uvicorn backend.main:app --reload        # terminal 1  (API: http://localhost:8000/docs)
streamlit run frontend/app.py            # terminal 2  (UI:  http://localhost:8501)
```

Demo logins (password `password123`): `priya@example.com` (orders ORD1001-1004),
`rahul@example.com` (ORD1005-1006). The database is created and seeded automatically on first start;
reset it any time with `python -m backend.database.seed`.

## Two modes
| | No API key | With `OPENAI_API_KEY` |
|---|---|---|
| Routing | intent rules -> tools | LangChain tool-calling agent chooses tools |
| Wording | templated | natural LLM replies |
| Embeddings | local hashing (demo quality) | OpenAI embeddings |

Security, ownership checks and confirmations are identical in both modes.
If you add a key after running once, you do not need to delete `chroma_store/` (each embedding type uses its own collection).

## Architecture
- `backend/api` routers: auth, chat, orders, support, mock external APIs
- `backend/services` business logic: `order_service` (ownership + eligibility), `chat_service` (one turn), `safety`
- `backend/tools` LangChain tools (built per request, bound to the signed-in customer)
- `backend/agents` agent, rule-based fallback, intent classifier
- `backend/rag` loader -> splitter -> embeddings -> ChromaDB retriever (policies/FAQs only)
- `backend/database` SQLAlchemy models, CRUD, seed data
- Live order data always comes from the database / shipment and payment APIs, never from the vector store.

## Key safeguards
- Customer identity comes only from the JWT; every order query filters by it ("not yours" = "not found").
- cancel / refund / return only register a pending action; a code-level YES executes it (10-minute expiry,
  eligibility re-checked at execution; any other message discards it).
- Prompt-injection heuristics, input length/format validation, per-customer and per-IP rate limits (in-memory;
  use Redis with several workers), timeouts + retry on external APIs, friendly DB/API error messages.

## Support operations (tickets, calls, dashboard)

- **Ticketing:** the assistant creates a ticket (priority and category set automatically) when a customer asks for a human or reports a problem it cannot resolve.
- **Agent dashboard (Streamlit):** staff sign in to view, escalate and resolve tickets, call the support phone, and delete or bulk-clean old tickets. Run it with `streamlit run frontend/app.py`, then open the "agent dashboard" page.
- **Call notifications (Twilio):** when a ticket qualifies, the backend places a phone call to the support number, with retries, a minimum interval between calls, call logs and a dashboard fallback if the call fails. Set `CALL_PROVIDER=log` to simulate calls without Twilio. On a Twilio trial account the call plays Twilio's sample message instead of the ticket details.
- **Voice replies:** text-to-speech for assistant replies (Edge TTS by default). The audio is generated while the reply is being prepared, so the voice starts together with the text.

Calls need `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` and `SUPPORT_PHONE` in `.env`. Never commit `.env`.

## Sample requests
```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"priya@example.com","password":"password123"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s -X POST localhost:8000/chat -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"message":"Where is my order ORD1001?"}'
```

## Going to production
Switch `DATABASE_URL` to PostgreSQL, replace the mock APIs (`USE_INPROCESS_MOCK_APIS=false`, `ORDER_API_BASE_URL`),
set strong `JWT_SECRET`/`INTERNAL_API_KEY`, use Redis for rate limiting, and add Alembic migrations.

## Common errors
- `ModuleNotFoundError: backend` -> run from the project root.
- Streamlit says it can't reach the server -> start uvicorn first (or set `API_URL`).
- Chroma/embedding dimension error after changing models -> delete `chroma_store/`.
