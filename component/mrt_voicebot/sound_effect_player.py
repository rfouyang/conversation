from pathlib import Path
import subprocess
import time

from component.mrt_voicebot.audio_input import AudioInput, FRAME_BYTES


MAX_DURATION_MS = 600
BLUETOOTH_TAIL_MS = 200


class SoundEffectPlayer:
    """Play a local sound effect through the default speaker."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).resolve()
        self._audio = self._decode()

    def _decode(self) -> bytes:
        result = subprocess.run(
            [
                "gst-launch-1.0",
                "-q",
                "filesrc",
                f"location={self._path}",
                "!",
                "qtdemux",
                "!",
                "decodebin",
                "!",
                "audioconvert",
                "!",
                "audioresample",
                "!",
                "audio/x-raw,format=S16LE,rate=16000,channels=1",
                "!",
                "fdsink",
                "fd=1",
            ],
            check=True,
            stdout=subprocess.PIPE,
        )
        audio = result.stdout[: 16_000 * 2 * MAX_DURATION_MS // 1_000]
        padding = (-len(audio)) % FRAME_BYTES
        return audio + bytes(padding)

    def play(self, audio: AudioInput) -> None:
        audio.use_raw_microphone(True)
        try:
            audio.add_playback(self._audio)
            while audio.playback_active:
                time.sleep(0.01)
            # PortAudio has handed off the final frame, but Bluetooth is still
            # playing it. Do not let that delayed cue become BytePlus's first
            # detected utterance.
            time.sleep(BLUETOOTH_TAIL_MS / 1_000)
            audio.discard_microphone()
        finally:
            audio.use_raw_microphone(False)
