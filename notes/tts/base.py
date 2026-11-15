import io
import wave
from dataclasses import dataclass
from typing import Protocol

import lameenc

from ..llm.base import PODCAST_HOSTS

SAMPLE_RATE = 24000  # Hz, 16-bit mono PCM — what Gemini TTS emits
MP3_BITRATE_KBPS = 64  # plenty for mono speech; ~0.5MB/min vs 2.9MB/min raw


def script_turns(script):
    """Split a 'Host: line' transcript into (host, text) speaker turns.

    Unlabelled lines are continuations of the current turn; leading
    unlabelled text is attributed to the first host so no text is dropped.
    """
    turns = []
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        for host in PODCAST_HOSTS:
            label = f"{host}:"
            if stripped.startswith(label):
                turns.append((host, [stripped[len(label):].strip()]))
                break
        else:
            if turns:
                turns[-1][1].append(stripped)
            else:
                turns.append((PODCAST_HOSTS[0], [stripped]))
    return [(host, " ".join(lines)) for host, lines in turns]


@dataclass
class TTSResult:
    audio_mp3: bytes
    duration_seconds: float
    audio_tokens: int = 0


class TTSClient(Protocol):
    provider: str

    def synthesize(self, script: str) -> TTSResult: ...


def pcm_to_wav(pcm_bytes):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SAMPLE_RATE)
        f.writeframes(pcm_bytes)
    return buffer.getvalue()


def pcm_to_mp3(pcm_bytes, bitrate_kbps=MP3_BITRATE_KBPS, sample_rate=SAMPLE_RATE):
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(bitrate_kbps)
    encoder.set_in_sample_rate(sample_rate)
    encoder.set_channels(1)
    encoder.set_quality(2)  # 0 best/slowest .. 9 worst; 2 = high
    return bytes(encoder.encode(pcm_bytes)) + bytes(encoder.flush())


def pcm_duration_seconds(pcm_bytes, sample_rate=SAMPLE_RATE):
    return len(pcm_bytes) / (sample_rate * 2)
