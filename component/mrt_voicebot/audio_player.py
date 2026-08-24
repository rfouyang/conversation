from collections import deque
from queue import Empty, Queue
from threading import Event, Thread

import numpy as np

from component.mrt_voicebot.audio_input import AudioInput, FRAME_BYTES
from util.byteplus_tts_helper import BytePlusTTSHelper


ECHO_TAIL_FRAMES = 40
VERIFY_FRAMES = 20


class AudioPlayer:
    """Stream TTS and return continuous microphone audio after a barge-in."""

    def __init__(self, tts: BytePlusTTSHelper, audio: AudioInput) -> None:
        self._tts = tts
        self._audio = audio
        self._sentences: Queue[str | None] = Queue()
        self._stop = Event()
        self._synthesis_done = Event()
        self._interrupted = Event()
        self._interruption_audio = b""
        self._error: BaseException | None = None
        self._synthesizer = Thread(target=self._synthesize, daemon=True)
        self._monitor = Thread(target=self._listen, daemon=True)

    @property
    def interrupted(self) -> bool:
        return self._interrupted.is_set()

    @property
    def interruption_event(self) -> Event:
        return self._interrupted

    def start(self) -> None:
        self._audio.discard_microphone()
        self._audio.reset_aec()
        self._synthesizer.start()
        self._monitor.start()

    def add(self, sentence: str) -> None:
        if not self.interrupted:
            self._sentences.put(sentence)

    def finish(self) -> bytes:
        self._sentences.put(None)
        if self.interrupted:
            self._monitor.join()
            return self._interruption_audio
        self._synthesizer.join()
        self._monitor.join()
        if self._error:
            raise self._error
        return self._interruption_audio

    def _synthesize(self) -> None:
        try:
            while not self._stop.is_set() and (sentence := self._sentences.get()) is not None:
                buffer = bytearray()
                for audio in self._tts.stream(sentence, sample_rate=16_000, audio_format="pcm"):
                    if self._stop.is_set():
                        break
                    buffer.extend(audio)
                    while len(buffer) >= FRAME_BYTES:
                        self._audio.add_playback(bytes(buffer[:FRAME_BYTES]))
                        del buffer[:FRAME_BYTES]
                if buffer and not self._stop.is_set():
                    buffer.extend(bytes(FRAME_BYTES - len(buffer)))
                    self._audio.add_playback(bytes(buffer))
        except BaseException as error:
            self._error = error
            self._stop.set()
        finally:
            self._synthesis_done.set()

    def _listen(self) -> None:
        history: deque[bytes] = deque(maxlen=200)
        speech_window: deque[bool] = deque(maxlen=20)
        quiet_frames = 0
        armed = False

        try:
            while not self._stop.is_set():
                try:
                    pcm, probability = self._audio.read_frame(timeout=0.1)
                except Empty:
                    continue

                history.append(pcm)
                samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
                rms = float(np.sqrt(np.mean(samples**2)))
                speech = probability >= 0.70 and rms >= 500
                quiet_frames = 0 if speech else quiet_frames + 1
                armed |= quiet_frames >= 10

                if armed and self._audio.playback_active:
                    speech_window.append(speech)
                    if len(speech_window) == 20 and sum(speech_window) >= 10:
                        self._audio.pause_playback()
                        if self._verify_speech(history):
                            self._capture_interruption(history)
                            return
                        self._audio.resume_playback()
                        speech_window.clear()
                        quiet_frames = 0
                        armed = False
                else:
                    speech_window.clear()

                if self._synthesis_done.is_set() and not self._audio.playback_active:
                    return
        except BaseException as error:
            self._error = error
            self._stop.set()

    def _verify_speech(self, history: deque[bytes]) -> bool:
        """Confirm speech after the paused speaker's short echo tail."""
        speech_frames = 0
        for index in range(ECHO_TAIL_FRAMES + VERIFY_FRAMES):
            pcm, probability = self._audio.read_frame()
            history.append(pcm)
            if index < ECHO_TAIL_FRAMES:
                continue
            samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(samples**2)))
            speech_frames += probability >= 0.70 and rms >= 500
        return speech_frames >= 5

    def _capture_interruption(self, history: deque[bytes]) -> None:
        self._interrupted.set()
        self._stop.set()
        self._audio.clear_playback()
        self._interruption_audio = b"".join(history)
