import argparse
import json
from pathlib import Path
import shutil
import tarfile
import tempfile

from huggingface_hub import hf_hub_download
import requests


BASE_DIR = Path(__file__).resolve().parent


class ModelDownloader:
    """Download the local models used by the conversation service."""

    def __init__(self, model_dir: Path = BASE_DIR) -> None:
        self.model_dir = model_dir

    def download(self, names: list[str]) -> None:
        selected = self.names if "all" in names else names
        for name in selected:
            print(f"[{name}]")
            getattr(self, f"download_{name}")()

    @property
    def names(self) -> tuple[str, ...]:
        return "kws", "funasr", "kokoro"

    def download_kws(self) -> None:
        self._download_archive(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
            "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
            self.model_dir / "kws",
            [
                "tokens.txt",
                "bpe.model",
                "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
            ],
        )

    def download_funasr(self) -> None:
        asr_dir = self.model_dir / "funasr" / "asr"
        self._download_files(
            "manyeyes/AliParaformerAsr-large-onnx-offline",
            asr_dir,
            ["README.md", "am.mvn", "asr.yaml", "model.onnx", "tokens.txt", "example/0.wav"],
        )
        self._copy(asr_dir / "asr.yaml", asr_dir / "config.yaml")
        tokens = (asr_dir / "tokens.txt").read_text(encoding="utf-8").splitlines()
        self._write_json(asr_dir / "tokens.json", tokens)

        vad_dir = self.model_dir / "funasr" / "vad"
        self._download_files(
            "manyeyes/speech_fsmn_vad_zh-cn-16k-common-onnx",
            vad_dir,
            ["README.md", "vad.mvn", "vad.yaml", "model.onnx", "example/0.wav"],
        )
        config = (vad_dir / "vad.yaml").read_text(encoding="utf-8")
        self._write_text(vad_dir / "config.yaml", config.replace("vad_post_conf:", "model_conf:"))

    def download_kokoro(self) -> None:
        target_dir = self.model_dir / "tts" / "kokoro"
        model_names = ("model.onnx", "kokoro-v1.1-zh.onnx")
        files = ["voices.bin", "tokens.txt"]
        if not any((target_dir / name).is_file() for name in model_names):
            files.insert(0, "model.onnx")
        self._download_files(
            "csukuangfj/kokoro-multi-lang-v1_1",
            target_dir,
            files,
        )

    @staticmethod
    def _download_files(repo: str, target_dir: Path, files: list[str]) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        for filename in files:
            target = target_dir / filename
            if target.is_file() and target.stat().st_size:
                print(f"  ready: {target.relative_to(BASE_DIR)}")
                continue
            print(f"  downloading: {repo}/{filename}")
            hf_hub_download(repo_id=repo, filename=filename, local_dir=target_dir)

    @staticmethod
    def _download_archive(url: str, target_dir: Path, files: list[str]) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        missing = [name for name in files if not (target_dir / name).is_file()]
        if not missing:
            print(f"  ready: {target_dir.relative_to(BASE_DIR)}")
            return

        print(f"  downloading: {url}")
        with tempfile.TemporaryFile() as archive_file:
            with requests.get(url, stream=True, timeout=120) as response:
                response.raise_for_status()
                for chunk in response.iter_content(1024 * 1024):
                    archive_file.write(chunk)
            archive_file.seek(0)
            with tarfile.open(fileobj=archive_file, mode="r:bz2") as archive:
                members = {Path(member.name).name: member for member in archive.getmembers()}
                for filename in missing:
                    source = archive.extractfile(members[filename])
                    if source is None:
                        raise FileNotFoundError(f"{filename} is missing from {url}")
                    target = target_dir / filename
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("wb") as output:
                        shutil.copyfileobj(source, output)

    @staticmethod
    def _copy(source: Path, target: Path) -> None:
        if not target.is_file():
            shutil.copy2(source, target)

    @staticmethod
    def _write_json(path: Path, value: object) -> None:
        if not path.is_file():
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _write_text(path: Path, value: str) -> None:
        if not path.is_file():
            path.write_text(value, encoding="utf-8")


def main() -> None:
    downloader = ModelDownloader()
    parser = argparse.ArgumentParser(description="Download conversation service models")
    parser.add_argument("models", nargs="*", choices=(*downloader.names, "all"))
    downloader.download(parser.parse_args().models or ["all"])


if __name__ == "__main__":
    main()
