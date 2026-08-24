from collections import deque
from queue import Empty, Full, Queue
from threading import Lock

import sounddevice as sd

from component.mrt_voicebot.echo_canceller import EchoCanceller


SAMPLE_RATE = 16_000
FRAME_SAMPLES = 160
FRAME_BYTES = FRAME_SAMPLES * 2


class AudioInput:
    """Persistent microphone, speaker, and echo-cancellation engine."""

    def __init__(self) -> None:
        self._aec = EchoCanceller(SAMPLE_RATE)
        self._microphone_audio: Queue[tuple[bytes, float]] = Queue(maxsize=1_000)
        self._speaker_audio: deque[bytes] = deque()
        self._speaker_buffer = bytearray()
        self._playback = bytes(FRAME_BYTES)
        self._paused = False
        self._raw_capture = False
        self._lock = Lock()
        self._aec_lock = Lock()
        self._microphone = sd.RawInputStream(
            channels=1, dtype="int16", samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES, latency="low", callback=self._capture,
        )
        self._speaker = sd.RawOutputStream(
            channels=1, dtype="int16", samplerate=SAMPLE_RATE,
            blocksize=FRAME_SAMPLES, latency="low", callback=self._play,
        )

    def __enter__(self) -> "AudioInput":
        self._microphone.start()
        self._speaker.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.clear_playback()
        self._speaker.stop()
        self._microphone.stop()
        self._speaker.close()
        self._microphone.close()

    def add_playback(self, audio: bytes) -> None:
        with self._lock:
            self._speaker_audio.append(audio)

    def clear_playback(self) -> None:
        with self._lock:
            self._speaker_audio.clear()
            self._speaker_buffer.clear()
            self._paused = False

    def pause_playback(self) -> None:
        with self._lock:
            self._paused = True

    def resume_playback(self) -> None:
        with self._lock:
            self._paused = False

    @property
    def playback_active(self) -> bool:
        with self._lock:
            return bool(self._speaker_audio or self._speaker_buffer)

    def read_frame(self, timeout: float = 1.0) -> tuple[bytes, float]:
        return self._microphone_audio.get(timeout=timeout)

    def read(self, frames: int) -> bytes:
        audio = bytearray()
        while len(audio) < frames * 2:
            frame, _probability = self.read_frame()
            audio.extend(frame)
        return bytes(audio[: frames * 2])

    def discard_microphone(self) -> None:
        while True:
            try:
                self._microphone_audio.get_nowait()
            except Empty:
                return

    def reset_aec(self) -> None:
        with self._aec_lock:
            self._aec.reset()

    def use_raw_microphone(self, enabled: bool) -> None:
        self._raw_capture = enabled

    def _capture(self, audio: bytes, *_args: object) -> None:
        microphone = bytes(audio)
        with self._aec_lock:
            clean = self._aec.process(microphone, self._playback)
        frame = (
            microphone if self._raw_capture else clean.pcm,
            clean.speech_probability,
        )
        try:
            self._microphone_audio.put_nowait(frame)
        except Full:
            try:
                self._microphone_audio.get_nowait()
                self._microphone_audio.put_nowait(frame)
            except (Empty, Full):
                pass

    def _play(self, output: memoryview, *_args: object) -> None:
        with self._lock:
            if self._paused:
                playback = bytes(FRAME_BYTES)
            else:
                while len(self._speaker_buffer) < FRAME_BYTES and self._speaker_audio:
                    self._speaker_buffer.extend(self._speaker_audio.popleft())
                if len(self._speaker_buffer) >= FRAME_BYTES:
                    playback = bytes(self._speaker_buffer[:FRAME_BYTES])
                    del self._speaker_buffer[:FRAME_BYTES]
                else:
                    playback = bytes(FRAME_BYTES)
        self._playback = playback
        output[:] = playback
