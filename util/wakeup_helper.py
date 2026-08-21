from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
import sounddevice as sd

import sherpa_onnx


BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "models" / "kws"
MODEL_FILES = {
    "tokens": MODEL_DIR / "tokens.txt",
    "encoder": MODEL_DIR / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    "decoder": MODEL_DIR / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    "joiner": MODEL_DIR / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    "keywords": MODEL_DIR / "keywords.txt",
}


@dataclass(frozen=True, slots=True)
class WakeupConfig:
    sample_rate: int = 16_000
    block_duration: float = 0.1
    num_threads: int = 1
    provider: str = "cpu"
    keywords_score: float = 1.5
    keywords_threshold: float = 0.25


class WakeupHelper:
    """Listen to a microphone and invoke a callback when a keyword is heard."""

    def __init__(self, on_wakeup: Callable[[str], None], config: WakeupConfig | None = None) -> None:
        self._config = config or WakeupConfig()
        self._on_wakeup = on_wakeup
        self._stop_event = Event()
        self._validate_model_files()

        self._spotter = sherpa_onnx.KeywordSpotter(
            tokens=str(MODEL_FILES["tokens"]),
            encoder=str(MODEL_FILES["encoder"]),
            decoder=str(MODEL_FILES["decoder"]),
            joiner=str(MODEL_FILES["joiner"]),
            keywords_file=str(MODEL_FILES["keywords"]),
            num_threads=self._config.num_threads,
            provider=self._config.provider,
            max_active_paths=4,
            keywords_score=self._config.keywords_score,
            keywords_threshold=self._config.keywords_threshold,
            num_trailing_blanks=1,
        )
        self._stream = self._spotter.create_stream()

    def listen_forever(self, device: int | str | None = None) -> None:
        self._stop_event.clear()
        frames_per_block = int(
            self._config.sample_rate * self._config.block_duration
        )

        with sd.InputStream(
            device=device,
            channels=1,
            dtype="float32",
            samplerate=self._config.sample_rate,
        ) as microphone:
            while not self._stop_event.is_set():
                samples, _overflowed = microphone.read(frames_per_block)
                self._stream.accept_waveform(
                    self._config.sample_rate,
                    samples.reshape(-1),
                )

                while self._spotter.is_ready(self._stream):
                    self._spotter.decode_stream(self._stream)

                keyword = self._spotter.get_result(self._stream)
                if keyword:
                    self._spotter.reset_stream(self._stream)
                    self._on_wakeup(keyword)

    def stop(self) -> None:
        """Request that ``listen_forever()`` return after its current block."""
        self._stop_event.set()

    def _validate_model_files(self) -> None:
        missing = [
            f"{name}={path}"
            for name, path in MODEL_FILES.items()
            if not path.is_file()
        ]
        if missing:
            raise FileNotFoundError("Missing wake-word model files: " + ", ".join(missing))


if __name__ == "__main__":
    helper = WakeupHelper(
        on_wakeup=lambda keyword: print(f"Wake word detected: {keyword}"),
    )

    try:
        helper.listen_forever()
    except KeyboardInterrupt:
        helper.stop()
