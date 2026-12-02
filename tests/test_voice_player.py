from frontend import voice_player as vp


def test_clean_for_speech_strips_markdown_and_links():
    assert vp.clean_for_speech("**Order** [ORD1001](http://x) is `shipped`") == "Order ORD1001 is shipped"


def test_clean_for_speech_truncates():
    assert len(vp.clean_for_speech("a" * 5000, max_chars=100)) == 100


def test_html_has_all_controls_and_audio():
    h = vp.build_player_html("Hello", audio_b64="QUJD", uid="m1")
    for ctl in ("play-m1", "pause-m1", "replay-m1", "mute-m1"):
        assert ctl in h
    assert "QUJD" in h and "speechSynthesis" in h  # mp3 plus browser fallback


def test_html_cannot_be_broken_by_message_text():
    h = vp.build_player_html("</script><script>alert(1)</script>")
    assert "</script><script>alert(1)" not in h


def test_autoplay_only_when_not_muted():
    assert "play();\n}" in vp.build_player_html("x", autoplay=True)
    assert "play();\n}" not in vp.build_player_html("x", autoplay=True, muted=True)


def test_extract_audio_failure_means_fallback():
    assert vp._extract_audio({"success": False})[0] is None
    assert vp._extract_audio({"success": True, "audio_base64": "QQ=="})[0] == "QQ=="


def test_cache_key_depends_on_text_and_voice():
    assert vp._cache_key("Hi", "a") == vp._cache_key("**Hi**", "a")
    assert vp._cache_key("Hi", "a") != vp._cache_key("Bye", "a")
    assert vp._cache_key("Hi", "a") != vp._cache_key("Hi", "b")


def test_fetch_speech_downloads_private_audio_url():
    import sys, types
    calls = []

    class R:
        def __init__(self, status, js=None, content=b"", headers=None):
            self.status_code, self._js, self.content, self.headers = status, js, content, headers or {}
        def json(self):
            return self._js

    fake = types.ModuleType("requests")
    def post(url, json=None, headers=None, timeout=None):
        calls.append(("POST", url, headers["Authorization"], json["language"]))
        return R(200, {"success": True, "audio_url": "/api/voice/audio/abc.mp3", "format": "mp3"})
    def get(url, headers=None, timeout=None):
        calls.append(("GET", url, headers["Authorization"], None))
        return R(200, content=b"ABC", headers={"content-type": "audio/mpeg"})
    fake.post, fake.get = post, get
    saved = sys.modules.get("requests")
    sys.modules["requests"] = fake
    try:
        b64, mime = vp.fetch_speech("http://api:8000/", "TOK", "Hello", "v")
    finally:
        if saved is not None:
            sys.modules["requests"] = saved
        else:
            del sys.modules["requests"]
    assert (b64, mime) == ("QUJD", "audio/mpeg")
    assert calls[0][1] == "http://api:8000/api/voice/synthesize"
    assert calls[1][1] == "http://api:8000/api/voice/audio/abc.mp3"
    assert all(c[2] == "Bearer TOK" for c in calls)


def test_for_tts_respects_server_limit_at_sentence_end():
    long = "Sentence one is here. " * 100
    out = vp._for_tts(long, 1000)
    assert len(out) <= 1000 and out.endswith(".")
