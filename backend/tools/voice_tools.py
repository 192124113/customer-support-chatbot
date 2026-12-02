"""Text-to-speech tool for the LangChain agent.

The web page already speaks every reply automatically (see frontend), so the agent should rarely
need this; it exists for when a customer explicitly asks to have something read aloud.
"""
from typing import Optional

from pydantic import BaseModel, Field

from backend.services import tts_service
from backend.tools.base import ToolContext, make_tool


class SpeechInput(BaseModel):
    text: str = Field(description="The exact text to read aloud.")
    voice: Optional[str] = Field(default=None, description="Optional voice name.")


def generate_speech_impl(ctx: ToolContext, text: str, voice: Optional[str] = None) -> dict:
    try:
        result = tts_service.synthesize(ctx.db, ctx.customer_id, text, voice)
    except tts_service.TTSError as exc:
        return {"success": False, "message": f"Voice is unavailable right now ({exc}). The text reply still works."}
    ctx.ui["audio"] = result
    return {"success": True, "message": "The audio is ready; the customer can play it in the chat window."}


def make_voice_tools(ctx: ToolContext) -> list:
    return [
        make_tool(ctx, "generate_speech",
                  "Turn text into spoken audio. Only use when the customer explicitly asks to hear "
                  "something read aloud; normal replies are already voiced automatically.",
                  SpeechInput, generate_speech_impl),
    ]
