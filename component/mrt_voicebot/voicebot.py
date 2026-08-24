from enum import StrEnum
from pathlib import Path

from component.mrt_voicebot.audio_input import AudioInput
from component.mrt_voicebot.audio_player import AudioPlayer
from component.mrt_voicebot.location import VoiceBotLocation
from component.mrt_voicebot.sound_effect_player import SoundEffectPlayer
from util.byteplus_asr_helper import BytePlusASRHelper
from util.byteplus_tts_helper import BytePlusTTSHelper
from util.llm_helper import OpenAIHelper
from util.llm_helper.tools import MRT
from util.wakeup_helper import WakeupHelper


class VoiceBotState(StrEnum):
    WAITING_WAKE = "waiting for wake word"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"


class MRTVoiceBot:
    """Wake word → BytePlus ASR → OpenAI → BytePlus TTS."""

    def __init__(self) -> None:
        base_dir = Path(__file__).resolve().parents[2]
        self._keyword = ""
        self._asr = BytePlusASRHelper()
        self._llm = OpenAIHelper()
        self._location = VoiceBotLocation.load(MRT)
        self._llm.add_context(self._location.prompt_context())
        self._tts = BytePlusTTSHelper()
        self._ding = SoundEffectPlayer(base_dir / "asset" / "ding.mp4")
        self._wakeup = WakeupHelper(self._on_wakeup)
        print(
            f"Voicebot location ({self._location.source}): "
            f"{self._location.location} | "
            f"Nearest MRT: {self._location.nearest_station} "
            f"({self._location.distance_km} km)"
        )

    def _set_state(self, state: VoiceBotState) -> None:
        print(f"[{state.value}]")

    def _on_wakeup(self, keyword: str) -> None:
        self._keyword = keyword
        self._wakeup.stop()

    def wait_for_wakeup(self) -> str:
        self._keyword = ""
        self._set_state(VoiceBotState.WAITING_WAKE)
        self._wakeup.listen_forever()
        print(f"Wake word: {self._keyword}")
        return self._keyword

    def handle_turn(
        self,
        audio: AudioInput,
        speech_timeout: float | None = 10,
        initial_audio: bytes = b"",
    ) -> tuple[bool, bytes]:
        self._set_state(VoiceBotState.LISTENING)
        audio.use_raw_microphone(True)
        try:
            message = self._asr.listen(
                speech_timeout=speech_timeout,
                initial_audio=initial_audio,
                audio_source=audio.read,
            )
        finally:
            audio.use_raw_microphone(False)
        if not message:
            return False, b""
        print(f"Passenger: {message}")

        self._set_state(VoiceBotState.THINKING)
        self._tts.set_language(message)
        player = AudioPlayer(self._tts, audio)
        player.start()

        sentences = self._llm.stream_sentence(
            message,
            stop_event=player.interruption_event,
        )
        for sentence in sentences:
            if player.interrupted:
                sentences.close()
                break
            self._set_state(VoiceBotState.SPEAKING)
            print(f"Assistant: {sentence}")
            player.add(sentence)
        interruption_audio = player.finish()
        if interruption_audio:
            self._set_state(VoiceBotState.INTERRUPTED)
        return True, interruption_audio

    def run(self) -> None:
        while True:
            self.wait_for_wakeup()
            self._llm.clear_memory()
            initial_audio = b""
            with AudioInput() as audio:
                self._ding.play(audio)
                while True:
                    active, initial_audio = self.handle_turn(
                        audio,
                        speech_timeout=None if initial_audio else 10,
                        initial_audio=initial_audio,
                    )
                    if not active:
                        break
