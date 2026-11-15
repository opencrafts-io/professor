import requests

from ..llm.base import PODCAST_HOSTS
from .base import TTSResult, pcm_duration_seconds, pcm_to_mp3, script_turns


class OpenAICompatTTSClient:
    """TTS via any server speaking OpenAI's POST /v1/audio/speech: VoiceStudio,
    LocalAI, OpenAI itself. These servers take one voice per request, so the
    episode is synthesized one speaker turn at a time and the PCM stitched
    before the single MP3 encode. The `pcm` response format is raw 24kHz
    16-bit mono per the OpenAI spec, which matches base.SAMPLE_RATE.
    """

    def __init__(self, base_url, model, voices, api_key="", timeout_seconds=120):
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._voices = dict(zip(PODCAST_HOSTS, voices))
        self._api_key = api_key
        self._timeout = timeout_seconds
        self.provider = f"openai-compat:{model}"

    def synthesize(self, script):
        headers = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        pcm = b""
        for host, text in script_turns(script):
            response = requests.post(
                f"{self._base_url}/v1/audio/speech",
                json={
                    "model": self._model,
                    "input": text,
                    "voice": self._voices[host],
                    "response_format": "pcm",
                },
                headers=headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
            pcm += response.content
        return TTSResult(
            audio_mp3=pcm_to_mp3(pcm),
            duration_seconds=pcm_duration_seconds(pcm),
            audio_tokens=0,
        )
