"""Voice controls for the Streamlit chat UI (play / pause / replay / mute / enable-disable).

Self-contained: only `fetch_speech` needs `requests`, only the two render helpers need
`streamlit` (imported lazily, so the HTML builder is unit-testable without Streamlit).

API CONTRACT (backend/api/voice.py):
    POST {API_URL}/api/voice/synthesize   Authorization: Bearer <customer jwt>
    body : {"text": "...", "voice": "en-IN-NeerjaNeural", "language": "en"}
    reply: {"success": true, "audio_url": "/api/voice/audio/<token>.mp3", "format": "mp3"}
           or {"success": false, "fallback": "browser"}  -> the browser's speechSynthesis is used.
    The audio URL is private (same customer token required), so it is downloaded here and
    embedded in the page as base64.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Optional

VOICES = {
    "Neerja (Indian English, female)": "en-IN-NeerjaNeural",
    "Prabhat (Indian English, male)": "en-IN-PrabhatNeural",
    "Aria (US English, female)": "en-US-AriaNeural",
    "Guy (US English, male)": "en-US-GuyNeural",
}

_MD = re.compile(r"[*_`#>]+")


def clean_for_speech(text: str, max_chars: int = 1500) -> str:
    """Strip markdown symbols/links so the voice doesn't read 'asterisk asterisk'."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text or "")
    text = _MD.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def _extract_audio(payload: dict) -> tuple[Optional[str], str]:
    if not isinstance(payload, dict) or not payload.get("success", False):
        return None, "audio/mpeg"
    b64 = payload.get("audio_base64") or payload.get("audio_b64")
    return (b64 or None), payload.get("mime_type") or "audio/mpeg"


def _for_tts(text: str, limit: int = 1000) -> str:
    text = clean_for_speech(text, 10_000)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[: end + 1] if end > limit // 2 else cut


def _cache_key(text: str, voice: str) -> tuple:
    """Keyed on the text itself, so 'Clear chat' (message indexes restart) can't serve stale audio."""
    return (hashlib.md5(clean_for_speech(text).encode("utf-8")).hexdigest(), voice)


def fetch_speech(api_url: str, token: str, text: str, voice: str, timeout: float = 20.0):
    """Return (audio_b64, mime). (None, mime) means: use the browser-voice fallback.

    Accepts either an inline base64 reply or a private audio URL (fetched with the same token).
    """
    import requests

    headers = {"Authorization": f"Bearer {token}"}
    base = api_url.rstrip("/")
    try:
        r = requests.post(
            f"{base}/api/voice/synthesize",
            json={"text": _for_tts(text), "voice": voice, "language": "en"},
            headers=headers,
            timeout=timeout,
        )
        if r.status_code != 200:
            return None, "audio/mpeg"
        payload = r.json()
        b64, mime = _extract_audio(payload)
        if b64:
            return b64, mime
        url = payload.get("audio_url") or payload.get("url") if isinstance(payload, dict) else None
        if url and payload.get("success", True):
            full = url if url.startswith("http") else f"{base}{url}"
            a = requests.get(full, headers=headers, timeout=timeout)
            if a.status_code == 200 and a.content:
                ctype = a.headers.get("content-type", "audio/mpeg").split(";")[0]
                return base64.b64encode(a.content).decode(), ctype
        return None, "audio/mpeg"
    except Exception:  # network/JSON problems must never break the chat
        return None, "audio/mpeg"


def _js(value) -> str:
    """JSON for embedding inside <script>; '</' escaped so text can't close the tag."""
    return json.dumps(value).replace("</", "<\\/")


def build_player_html(
    text: str,
    audio_b64: Optional[str] = None,
    mime: str = "audio/mpeg",
    autoplay: bool = False,
    muted: bool = False,
    lang: str = "en-IN",
    uid: str = "p",
) -> str:
    spoken = clean_for_speech(text)
    uid = re.sub(r"[^A-Za-z0-9_]", "_", uid)
    return f"""<div id="vp-{uid}" style="font-family:sans-serif;display:flex;gap:6px;align-items:center">
<button id="play-{uid}" title="Play">&#9654;</button>
<button id="pause-{uid}" title="Pause">&#10074;&#10074;</button>
<button id="replay-{uid}" title="Replay">&#8635;</button>
<button id="mute-{uid}" title="Mute">{'&#128263;' if muted else '&#128266;'}</button>
<span id="st-{uid}" style="font-size:12px;color:#777"></span>
</div>
<script>
(function() {{
  const TEXT = {_js(spoken)}, B64 = {_js(audio_b64 or "")}, MIME = {_js(mime)}, LANG = {_js(lang)};
  let muted = {_js(bool(muted))}, audio = null, speaking = false;
  const $ = id => document.getElementById(id + "-{uid}");
  const status = t => {{ $("st").textContent = t; }};
  const synth = window.speechSynthesis;

  function ensureAudio() {{
    if (!audio && B64) {{
      audio = new Audio("data:" + MIME + ";base64," + B64);
      audio.muted = muted;
      audio.onended = () => status("");
    }}
    return audio;
  }}
  function speakBrowser() {{
    if (!synth) {{ status("Voice not supported in this browser"); return; }}
    synth.cancel();
    const u = new SpeechSynthesisUtterance(TEXT);
    u.lang = LANG; u.volume = muted ? 0 : 1;
    u.onend = () => {{ speaking = false; status(""); }};
    speaking = true; synth.speak(u);
  }}
  function play() {{
    if (ensureAudio()) {{ audio.muted = muted; audio.play().catch(() => status("Tap play to listen")); status("Playing"); }}
    else if (synth && synth.paused) {{ synth.resume(); status("Playing"); }}
    else {{ speakBrowser(); status("Playing"); }}
  }}
  function pause() {{
    if (audio) audio.pause(); else if (synth) synth.pause();
    status("Paused");
  }}
  function replay() {{
    if (ensureAudio()) {{ audio.currentTime = 0; audio.muted = muted; audio.play().catch(() => {{}}); }}
    else speakBrowser();
    status("Playing");
  }}
  function toggleMute() {{
    muted = !muted;
    $("mute").innerHTML = muted ? "&#128263;" : "&#128266;";
    if (audio) audio.muted = muted;
    else if (muted && synth) synth.cancel();
  }}
  $("play").onclick = play; $("pause").onclick = pause;
  $("replay").onclick = replay; $("mute").onclick = toggleMute;
  {"play();" if autoplay and not muted else ""}
}})();
</script>"""


def sidebar_controls() -> dict:
    """Voice on/off, mute and voice choice. Returns the current settings dict."""
    import streamlit as st

    st.session_state.setdefault("voice_enabled", True)
    st.session_state.setdefault("voice_muted", False)
    st.session_state.setdefault("voice_name", "Neerja (Indian English, female)")
    with st.sidebar:
        st.subheader("Voice")
        st.toggle("Voice replies", key="voice_enabled")
        if st.session_state["voice_enabled"]:
            st.toggle("Mute", key="voice_muted")
            st.selectbox("Voice", list(VOICES), key="voice_name")
    return {
        "enabled": st.session_state["voice_enabled"],
        "muted": st.session_state["voice_muted"],
        "voice": VOICES[st.session_state["voice_name"]],
    }


def prefetch_voice(text: str, *, api_url: str, token: str, settings: dict) -> None:
    """Generate the speech now and keep it in the session cache.

    Call this while the "Typing..." spinner is still showing. The player then finds the audio
    already cached, so the text and the voice appear together instead of the voice lagging.
    """
    import streamlit as st

    if not settings.get("enabled"):
        return
    cache = st.session_state.setdefault("voice_cache", {})
    key = _cache_key(text, settings["voice"])
    if key not in cache:
        cache[key] = fetch_speech(api_url, token, text, settings["voice"])


def render_voice_player(text: str, *, api_url: str, token: str, settings: dict,
                        msg_id: str, autoplay: bool = False) -> None:
    """Call after st.write(text) for an assistant message: text shows first, audio follows."""
    import streamlit.components.v1 as components
    import streamlit as st

    if not settings.get("enabled"):
        return
    prefetch_voice(text, api_url=api_url, token=token, settings=settings)  # no-op if already cached
    b64, mime = st.session_state["voice_cache"][_cache_key(text, settings["voice"])]
    components.html(
        build_player_html(text, b64, mime, autoplay=autoplay, muted=settings["muted"], uid=msg_id),
        height=48,
    )
