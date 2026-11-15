from types import SimpleNamespace

from notes.tts.base import TTSResult
from notes.tts.fake import FakeTTSClient

SCRIPT = "Alex: Welcome.\nJordan: Today, Fourier series."


def _is_mp3(data):
    # LAME emits raw MPEG frames: 11-bit sync (0xFF + top 3 bits of next byte)
    return len(data) > 4 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0


def test_pcm_to_mp3_produces_valid_smaller_mp3():
    from notes.tts.base import pcm_to_mp3, pcm_to_wav

    pcm = b"\x00\x01" * 24000  # 1.0s of 24kHz 16-bit mono
    mp3 = pcm_to_mp3(pcm)
    assert _is_mp3(mp3)
    assert len(mp3) < len(pcm_to_wav(pcm)) / 4


def test_fake_tts_returns_mp3_with_duration():
    client = FakeTTSClient()
    result = client.synthesize(SCRIPT)
    assert isinstance(result, TTSResult)
    assert _is_mp3(result.audio_mp3)
    assert result.duration_seconds > 0
    assert client.scripts == [SCRIPT]
    assert client.provider == "fake"


def test_gemini_tts_builds_multispeaker_request_and_wraps_wav(monkeypatch):
    from notes.tts import gemini as tts_gemini

    calls = {}
    pcm = b"\x00\x01" * 24000  # exactly 1.0s of 24kHz 16-bit mono

    class StubModels:
        def generate_content(self, **kwargs):
            calls.update(kwargs)
            part = SimpleNamespace(inline_data=SimpleNamespace(data=pcm))
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))],
                usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=800),
            )

    monkeypatch.setattr(
        tts_gemini.genai, "Client", lambda api_key: SimpleNamespace(models=StubModels())
    )

    client = tts_gemini.GeminiTTSClient(api_key="key")
    result = client.synthesize(SCRIPT)

    speech_config = calls["config"].speech_config
    speakers = {
        c.speaker for c in speech_config.multi_speaker_voice_config.speaker_voice_configs
    }
    assert speakers == {"Alex", "Jordan"}
    assert _is_mp3(result.audio_mp3)
    assert result.duration_seconds == 1.0
    assert result.audio_tokens == 800
    assert "tts" in client.provider


def test_gemini_tts_defaults_to_a_live_model_and_verbatim_text(monkeypatch):
    # gemini-3.1-flash-tts-preview shuts down 2026-11-17; its 3.8 replacements
    # read `contents` as a verbatim transcript, so no prompt preamble.
    from notes.tts import gemini as tts_gemini

    calls = {}
    pcm = b"\x00\x01" * 24000

    class StubModels:
        def generate_content(self, **kwargs):
            calls.update(kwargs)
            part = SimpleNamespace(inline_data=SimpleNamespace(data=pcm))
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))],
                usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=800),
            )

    monkeypatch.setattr(
        tts_gemini.genai, "Client", lambda api_key: SimpleNamespace(models=StubModels())
    )

    tts_gemini.GeminiTTSClient(api_key="key").synthesize(SCRIPT)
    assert calls["model"] == "gemini-3.8-flash-tts"
    # one part per speaker turn, tagged via speech_metadata, label stripped
    parts = calls["contents"]
    assert [(p.speech_metadata.speaker, p.text) for p in parts] == [
        ("Alex", "Welcome."),
        ("Jordan", "Today, Fourier series."),
    ]


def test_script_parsing_glues_continuation_lines_to_their_turn(monkeypatch):
    from notes.tts import gemini as tts_gemini

    calls = {}
    pcm = b"\x00\x01" * 24000

    class StubModels:
        def generate_content(self, **kwargs):
            calls.update(kwargs)
            part = SimpleNamespace(inline_data=SimpleNamespace(data=pcm))
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))],
                usage_metadata=SimpleNamespace(prompt_token_count=1, candidates_token_count=1),
            )

    monkeypatch.setattr(
        tts_gemini.genai, "Client", lambda api_key: SimpleNamespace(models=StubModels())
    )

    script = "Alex: One sentence\nthat wraps onto a second line.\nJordan: Reply."
    tts_gemini.GeminiTTSClient(api_key="key").synthesize(script)
    assert [(p.speech_metadata.speaker, p.text) for p in calls["contents"]] == [
        ("Alex", "One sentence that wraps onto a second line."),
        ("Jordan", "Reply."),
    ]


def test_gemini_tts_unwraps_riff_wav_responses(monkeypatch):
    # The 3.8 TTS models return WAV with a RIFF header where the previews
    # returned raw PCM; the header must not be encoded as audio.
    import io
    import wave

    from notes.tts import gemini as tts_gemini

    pcm = b"\x00\x01" * 24000  # exactly 1.0s of 24kHz 16-bit mono
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(24000)
        f.writeframes(pcm)
    wav = buffer.getvalue()

    class StubModels:
        def generate_content(self, **kwargs):
            part = SimpleNamespace(inline_data=SimpleNamespace(data=wav))
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))],
                usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=800),
            )

    monkeypatch.setattr(
        tts_gemini.genai, "Client", lambda api_key: SimpleNamespace(models=StubModels())
    )

    result = tts_gemini.GeminiTTSClient(api_key="key").synthesize(SCRIPT)
    assert _is_mp3(result.audio_mp3)
    assert result.duration_seconds == 1.0


class _StubResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


def test_openai_compat_requests_one_turn_per_voice_and_stitches(monkeypatch):
    from notes.tts import openai_compat as oc

    posts = []
    half_second = b"\x00\x01" * 12000  # 0.5s of 24kHz 16-bit mono PCM

    def fake_post(url, json=None, headers=None, timeout=None):
        posts.append({"url": url, "json": json, "headers": headers})
        return _StubResponse(half_second)

    monkeypatch.setattr(oc.requests, "post", fake_post)

    client = oc.OpenAICompatTTSClient(
        base_url="http://tts.local:3900/",
        model="kittentts",
        voices=("voice-m", "voice-f"),
    )
    result = client.synthesize(SCRIPT)

    assert [p["url"] for p in posts] == ["http://tts.local:3900/v1/audio/speech"] * 2
    assert [(p["json"]["voice"], p["json"]["input"]) for p in posts] == [
        ("voice-m", "Welcome."),
        ("voice-f", "Today, Fourier series."),
    ]
    assert all(
        p["json"]["model"] == "kittentts" and p["json"]["response_format"] == "pcm"
        for p in posts
    )
    # loopback-style server without a key: no Authorization header sent
    assert all("Authorization" not in (p["headers"] or {}) for p in posts)
    assert _is_mp3(result.audio_mp3)
    assert result.duration_seconds == 1.0  # two stitched 0.5s turns
    assert result.audio_tokens == 0
    assert "kittentts" in client.provider


def test_openai_compat_sends_bearer_key_when_configured(monkeypatch):
    from notes.tts import openai_compat as oc

    posts = []

    def fake_post(url, json=None, headers=None, timeout=None):
        posts.append(headers)
        return _StubResponse(b"\x00\x01" * 2400)

    monkeypatch.setattr(oc.requests, "post", fake_post)

    oc.OpenAICompatTTSClient(
        base_url="http://tts.local:3900",
        model="kittentts",
        voices=("a", "b"),
        api_key="secret",
    ).synthesize(SCRIPT)
    assert all(h["Authorization"] == "Bearer secret" for h in posts)


def test_get_tts_client_honours_settings_backend(settings):
    from notes.services.generation import get_tts_client
    from notes.tts.gemini import GeminiTTSClient

    assert isinstance(get_tts_client(), FakeTTSClient)  # conftest forces "fake"
    settings.AI_TTS_BACKEND = "gemini"
    settings.GEMINI_API_KEY = "key"
    assert isinstance(get_tts_client(), GeminiTTSClient)


def test_get_tts_client_builds_openai_compat_from_settings(settings):
    from notes.services.generation import get_tts_client
    from notes.tts.openai_compat import OpenAICompatTTSClient

    settings.AI_TTS_BACKEND = "openai_compat"
    settings.AI_TTS_OPENAI_BASE_URL = "http://tts.local:3900"
    settings.AI_TTS_OPENAI_MODEL = "kittentts"
    settings.AI_TTS_OPENAI_VOICES = "voice-m, voice-f"
    settings.AI_TTS_OPENAI_API_KEY = ""
    client = get_tts_client()
    assert isinstance(client, OpenAICompatTTSClient)
