import argparse
from pathlib import Path
import time

import numpy as np
from funasr_onnx import Fsmn_vad


MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "funasr" / "vad"


class FunASRVADHelper:
    """FunASR FSMN voice activity detection on ONNX Runtime."""

    def __init__(self, model_dir: str | Path = MODEL_DIR, device_id: int = 0) -> None:
        self._model = Fsmn_vad(model_dir, device_id=device_id)

    @property
    def providers(self) -> list[str]:
        return self._model.ort_infer.session.get_providers()

    def detect(self, audio: str | Path | np.ndarray) -> list[list[int]]:
        """Return speech segments as ``[[start_ms, end_ms], ...]``."""
        result = self._model(str(audio) if isinstance(audio, Path) else audio)
        return result[0] if result else []


def main() -> None:
    default_wav = MODEL_DIR / "example" / "0.wav"
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", nargs="?", type=Path, default=default_wav)
    args = parser.parse_args()

    start = time.perf_counter()
    vad = FunASRVADHelper()
    result = vad.detect(args.wav)

    print(f"providers: {vad.providers}")
    print(f"audio: {args.wav}")
    print(f"segments (ms): {result}")
    print(f"elapsed (including model load): {time.perf_counter() - start:.2f}s")


if __name__ == "__main__":
    main()
