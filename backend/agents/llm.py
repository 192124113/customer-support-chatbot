"""LLM factory. Returns None when no API key is configured (rule-based mode)."""
import logging
from functools import lru_cache

from backend.config import get_settings

logger = logging.getLogger("support-bot.llm")


@lru_cache
def get_llm():
    s = get_settings()
    if not s.llm_enabled:
        logger.info("No OPENAI_API_KEY configured: running in rule-based mode")
        return None
    from langchain_openai import ChatOpenAI

    kwargs = {}
    if s.llm_base_url.strip():
        kwargs["base_url"] = s.llm_base_url.strip()
    return ChatOpenAI(
        model=s.llm_model,
        temperature=s.llm_temperature,
        api_key=s.openai_api_key,
        timeout=30,
        max_retries=2,
        **kwargs,
    )
