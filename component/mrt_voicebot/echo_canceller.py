from dataclasses import dataclass

import numpy as np
from pywebrtc_audio import AudioProcessor


@dataclass(frozen=True, slots=True)
class CleanAudio:
    pcm: bytes
    speech_probability: float


class EchoCanceller:
    """WebRTC AEC3 with noise suppression and voice probability."""

    def __init__(self, sample_rate: int = 16_000, delay_ms: int = 0) -> None:
        self._processor = AudioProcessor(
            sample_rate=sample_rate,
            echo_cancellation=True,
            noise_suppression=True,
            ns_level=2,
            stream_delay_ms=delay_ms,
        )

    def process(self, microphone: bytes, playback: bytes) -> CleanAudio:
        near = np.frombuffer(microphone, dtype=np.int16)
        far = np.frombuffer(playback, dtype=np.int16)
        clean = self._processor.process(near, far)
        return CleanAudio(clean.tobytes(), self._processor.speech_probability)

    def reset(self) -> None:
        self._processor.reset()
