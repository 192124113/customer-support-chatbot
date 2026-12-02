"""FastAPI entry point.

    uvicorn backend.main:app --reload
"""
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.api import auth, calls, chat, mock_apis, orders, support, tickets, voice
from backend.config import get_settings
from backend.database.connection import SessionLocal, init_db
from backend.database.seed import seed_if_empty
from backend.services.order_service import OrderError

settings = get_settings()
logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("support-bot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if seed_if_empty():
        logger.info("Demo data seeded (priya@example.com / rahul@example.com, password: password123)")
    try:
        from backend.rag.retriever import build_index

        logger.info("RAG index ready (%d chunks)", build_index())
    except Exception:  # noqa: BLE001
        logger.exception("RAG index build failed; FAQ answers will use the keyword fallback")
    logger.info("LLM mode: %s", "OpenAI agent" if settings.llm_enabled else "rule-based (no API key)")
    logger.info("Voice: %s | Support calls: %s%s", settings.tts_provider,
                settings.call_provider if settings.call_enabled else "disabled",
                "" if settings.support_phone else " (SUPPORT_PHONE not set: dashboard notices only)")
    yield


app = FastAPI(title="AI Customer Support Chatbot", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8501", "http://127.0.0.1:8501"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    logger.info("%s %s -> %s (%.0f ms)", request.method, request.url.path,
                response.status_code, (time.perf_counter() - started) * 1000)
    return response


@app.exception_handler(OrderError)
async def order_error_handler(_: Request, exc: OrderError):
    return JSONResponse(status_code=exc.http_status,
                        content={"detail": {"code": exc.code, "message": exc.message}})


@app.exception_handler(Exception)
async def unhandled_error_handler(_: Request, exc: Exception):
    logger.exception("Unhandled error")
    return JSONResponse(status_code=500, content={"detail": {
        "code": "INTERNAL_ERROR", "message": "Something went wrong on our side. Please try again."}})


app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(orders.router)
app.include_router(support.router)
app.include_router(mock_apis.router)
app.include_router(voice.router)
app.include_router(tickets.router)
app.include_router(calls.router)


@app.get("/health")
def health() -> dict:
    """Liveness check; also verifies the database connection."""
    db_ok = True
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "env": settings.app_env,
        "database": "ok" if db_ok else "error",
        "llm_mode": "openai" if settings.llm_enabled else "rule-based",
        "voice": settings.tts_provider,
        "calls": settings.call_provider if settings.call_enabled and settings.support_phone else "off",
    }
