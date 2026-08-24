import argparse
import base64
import json
import os
from pathlib import Path
import re
from typing import Iterator

from dotenv import load_dotenv
from langdetect import DetectorFactory, detect
from langdetect.lang_detect_exception import LangDetectException
import requests


BASE_DIR = Path(__file__).resolve().parent.parent
API_URL = "https://voice.ap-southeast-1.bytepluses.com/api/v3/tts/unidirectional"
DetectorFactory.seed = 0


class BytePlusTTSHelper:
    """Simple BytePlus Seed Speech streaming TTS client."""

    def __init__(
        self,
        english_chinese_speaker: str = "zh_female_yingyujiaoxue_uranus_bigtts",
        english_bahasa_speaker: str = "zh_female_vv_uranus_bigtts",
        api_key: str | None = None,
    ) -> None:
        load_dotenv(BASE_DIR / ".env")
        self.api_key = api_key or os.getenv("BYTEPLUS_API_KEY")
        if not self.api_key:
            raise ValueError("BYTEPLUS_API_KEY is missing from .env")
        self.english_chinese_speaker = english_chinese_speaker
        self.english_bahasa_speaker = english_bahasa_speaker
        self.language = "en"

    @staticmethod
    def language_for(text: str) -> str:
        if re.search(r"[\u3400-\u9fff]", text):
            return "zh"
        if re.search(r"[\u0900-\u097f]", text):
            return "hi"
        if re.search(r"[\u0b80-\u0bff]", text):
            return "ta"
        try:
            language = detect(text)
        except LangDetectException:
            return "en"
        return "ms" if language in {"id", "ms"} else "en"

    def speaker_for(self, text: str) -> str:
        language = self.language_for(text)
        if language == "en":
            language = self.language
        if language == "ms":
            return self.english_bahasa_speaker
        if language not in {"en", "zh"}:
            raise ValueError(f"BytePlus TTS voice is not configured for language: {language}")
        return self.english_chinese_speaker

    def set_language(self, text: str) -> None:
        language = self.language_for(text)
        self.language = language if language in {"en", "zh", "ms"} else "en"

    def stream(
        self,
        text: str,
        sample_rate: int = 24_000,
        audio_format: str = "mp3",
        style_prompt: str | None = None,
    ) -> Iterator[bytes]:
        request = {
            "text": text,
            "speaker": self.speaker_for(text),
            "additions": json.dumps(
                {
                    "disable_markdown_filter": True,
                    "enable_language_detector": True,
                }
            ),
            "audio_params": {"format": audio_format, "sample_rate": sample_rate},
        }
        if style_prompt:
            request["context_texts"] = [style_prompt]
        payload = {"req_params": request}
        response = requests.post(
            API_URL,
            headers={
                "x-api-key": self.api_key,
                "X-Api-Resource-Id": "seed-tts-2.0",
                "Content-Type": "application/json",
            },
            json=payload,
            stream=True,
            timeout=60,
        )
        response.raise_for_status()

        for line in response.iter_lines():
            if not line:
                continue
            message = json.loads(line)
            if message.get("code") not in (0, 20_000_000):
                raise RuntimeError(message.get("message", "BytePlus TTS failed"))
            if message.get("data"):
                yield base64.b64decode(message["data"])

    def synthesize(
        self,
        text: str,
        sample_rate: int = 24_000,
        style_prompt: str | None = None,
    ) -> bytes:
        return b"".join(self.stream(text, sample_rate, style_prompt=style_prompt))

    def save(
        self,
        text: str,
        path: str | Path = "byteplus_tts_test.mp3",
        sample_rate: int = 24_000,
        style_prompt: str | None = None,
    ) -> Path:
        path = Path(path)
        path.write_bytes(self.synthesize(text, sample_rate, style_prompt))
        return path


def demo1(text: str, output: Path) -> None:
    tts = BytePlusTTSHelper()
    path = tts.save(text, output)
    print(f"Saved {path.resolve()} ({path.stat().st_size} bytes)")


def demo2(text: str, output: Path) -> None:
    style = (
        "Speak warmly and patiently like a Singapore MRT information-desk "
        "assistant. Use a natural conversational tone and moderate speed."
    )
    path = BytePlusTTSHelper().save(text, output, style_prompt=style)
    print(f"Saved styled speech to {path.resolve()} ({path.stat().st_size} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", default="1 2 3 4 5")
    parser.add_argument("--output", type=Path, default=Path("byteplus_tts_test.mp3"))
    args = parser.parse_args()
    demo1(args.text, args.output)
    demo2(args.text, args.output.with_stem(f"{args.output.stem}_styled"))


if __name__ == "__main__":
    main()
