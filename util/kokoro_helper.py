import argparse
from pathlib import Path
import time
import wave

from misaki.espeak import EspeakG2P
from misaki.zh import ZHG2P
import numpy as np
import onnxruntime as ort
import sounddevice as sd


MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "tts" / "kokoro"
SAMPLE_RATE = 24_000


class KokoroHelper:
    """English and Chinese Kokoro TTS using general ONNX Runtime."""

    def __init__(self, speaker_id: int = 3, model_dir: str | Path = MODEL_DIR) -> None:
        model_dir = Path(model_dir)
        providers = ort.get_available_providers()
        if "CUDAExecutionProvider" not in providers:
            raise RuntimeError(f"CUDAExecutionProvider is unavailable: {providers}")

        model_path = model_dir / "model.onnx"
        if not model_path.is_file():
            model_path = model_dir / "kokoro-v1.1-zh.onnx"
        self._session = ort.InferenceSession(
            str(model_path),
            providers=["CUDAExecutionProvider"],
        )
        self._tokens = self._load_tokens(model_dir / "tokens.txt")
        self._voices = np.fromfile(model_dir / "voices.bin", dtype=np.float32).reshape(
            103, 510, 256
        )
        if not 0 <= speaker_id < len(self._voices):
            raise ValueError(f"speaker_id must be between 0 and {len(self._voices) - 1}")
        self._speaker_id = speaker_id

        english = EspeakG2P("en-us")
        self._g2p = ZHG2P(version="1.1", en_callable=lambda text: english(text)[0])

    @staticmethod
    def _load_tokens(path: Path) -> dict[str, int]:
        tokens = {}
        with path.open(encoding="utf-8") as file:
            for line in file:
                token, index = line.rstrip("\n").rsplit(" ", 1)
                tokens[token] = int(index)
        return tokens

    @property
    def sample_rate(self) -> int:
        return SAMPLE_RATE

    def synthesize(self, text: str, speed: float = 1.0) -> np.ndarray:
        phonemes, _ = self._g2p(text)
        token_ids = [self._tokens[p] for p in phonemes if p in self._tokens]
        if not token_ids:
            raise ValueError("Text produced no supported Kokoro phonemes")
        if len(token_ids) > 510:
            raise ValueError("Text is too long; use at most 510 phonemes")

        style = self._voices[self._speaker_id, len(token_ids) - 1][None, :]
        audio = self._session.run(
            ["audio"],
            {
                "tokens": np.array([[0, *token_ids, 0]], dtype=np.int64),
                "style": style,
                "speed": np.array([speed], dtype=np.float32),
            },
        )[0]
        return np.asarray(audio, dtype=np.float32).reshape(-1)

    def save(self, text: str, path: str | Path, speed: float = 1.0) -> Path:
        path = Path(path)
        audio = np.clip(self.synthesize(text, speed), -1.0, 1.0)
        pcm = (audio * 32767).astype(np.int16)
        with wave.open(str(path), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(self.sample_rate)
            file.writeframes(pcm.tobytes())
        return path

    def speak(self, text: str, speed: float = 1.0) -> None:
        audio = self.synthesize(text, speed)
        sd.play(audio, self.sample_rate)
        sd.wait()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", default="你好，这是 Kokoro. Hello from Jetson Thor.")
    parser.add_argument("--output", type=Path, default=Path("kokoro_test.wav"))
    args = parser.parse_args()

    start = time.perf_counter()
    kokoro = KokoroHelper()
    output = kokoro.save(args.text, args.output)

    with wave.open(str(output), "rb") as file:
        duration = file.getnframes() / file.getframerate()

    print(f"onnxruntime: {ort.__version__}")
    print(f"providers: {ort.get_available_providers()}")
    print(f"audio: {duration:.2f}s")
    print(f"elapsed (including model load): {time.perf_counter() - start:.2f}s")
    print(f"saved: {output.resolve()}")


if __name__ == "__main__":
    main()
