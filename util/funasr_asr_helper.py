import argparse
from pathlib import Path
import time

import numpy as np
from funasr_onnx import Paraformer


MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "funasr" / "asr"


class FunASRASRHelper:
    """FunASR Paraformer speech recognition on ONNX Runtime."""

    def __init__(self, model_dir: str | Path = MODEL_DIR, device_id: int = 0) -> None:
        self._model = Paraformer(model_dir, device_id=device_id)

    @property
    def providers(self) -> list[str]:
        return self._model.ort_infer.session.get_providers()

    def transcribe(self, audio: str | Path | np.ndarray) -> str:
        result = self._model(str(audio) if isinstance(audio, Path) else audio)
        if not result:
            return ""
        prediction = result[0]["preds"]
        return prediction[0] if isinstance(prediction, tuple) else prediction


def main() -> None:
    default_wav = MODEL_DIR / "example" / "0.wav"
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", nargs="?", type=Path, default=default_wav)
    args = parser.parse_args()

    start = time.perf_counter()
    asr = FunASRASRHelper()
    result = asr.transcribe(args.wav)

    print(f"providers: {asr.providers}")
    print(f"audio: {args.wav}")
    print(f"text: {result}")
    print(f"elapsed (including model load): {time.perf_counter() - start:.2f}s")


if __name__ == "__main__":
    main()
