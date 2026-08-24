import argparse
import asyncio
from collections.abc import Callable
import gzip
import json
import os
from pathlib import Path
import struct
import uuid
import wave

import aiohttp
from dotenv import load_dotenv
import numpy as np
import sounddevice as sd


BASE_DIR = Path(__file__).resolve().parent.parent
API_URL = "wss://voice.ap-southeast-1.bytepluses.com/api/v3/sauc/bigmodel_async"


class BytePlusASRHelper:
    """BytePlus Seed ASR 2.0 bidirectional streaming client."""

    def __init__(self, api_key: str | None = None, packet_ms: int = 200) -> None:
        load_dotenv(BASE_DIR / ".env")
        self.api_key = api_key or os.getenv("BYTEPLUS_API_KEY")
        if not self.api_key:
            raise ValueError("BYTEPLUS_API_KEY is missing from .env")
        self.packet_ms = packet_ms

    @staticmethod
    def _frame(message_type: int, sequence: int, payload: bytes, last: bool = False) -> bytes:
        flags = 3 if last else 1
        header = bytes([0x11, message_type << 4 | flags, 0x11, 0x00])
        compressed = gzip.compress(payload)
        sequence = -sequence if last else sequence
        return header + struct.pack(">iI", sequence, len(compressed)) + compressed

    @staticmethod
    def _parse(data: bytes) -> dict:
        header_size = (data[0] & 0x0F) * 4
        message_type = data[1] >> 4
        flags = data[1] & 0x0F
        compression = data[2] & 0x0F
        payload = data[header_size:]

        if flags & 1:
            payload = payload[4:]
        if flags & 4:
            payload = payload[4:]
        if message_type == 9:
            payload = payload[4:]
        elif message_type == 15:
            code = struct.unpack(">i", payload[:4])[0]
            size = struct.unpack(">I", payload[4:8])[0]
            message = payload[8 : 8 + size]
            if compression == 1:
                message = gzip.decompress(message)
            raise RuntimeError(f"BytePlus ASR error {code}: {message.decode(errors='replace')}")

        if not payload:
            return {}
        if compression == 1:
            payload = gzip.decompress(payload)
        return json.loads(payload)

    @staticmethod
    def _read_wav(path: str | Path) -> bytes:
        with wave.open(str(path), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16_000):
                raise ValueError("Audio must be mono 16-bit PCM WAV at 16 kHz")
            return audio.readframes(audio.getnframes())

    def _headers(self) -> dict[str, str]:
        return {
            "X-Api-Key": self.api_key,
            "X-Api-Resource-Id": "volc.seedasr.sauc.duration",
            "X-Api-Request-Id": str(uuid.uuid4()),
        }

    @staticmethod
    def _config() -> dict:
        return {
            "user": {"uid": "conversation"},
            "audio": {"format": "pcm", "codec": "raw", "rate": 16_000, "bits": 16, "channel": 1},
            "request": {
                "model_name": "bigmodel",
                "enable_itn": True,
                "enable_punc": True,
                "enable_nonstream": True,
                "show_utterances": True,
                "end_window_size": 1_000,
                "force_to_speech_time": 100,
            },
        }

    @staticmethod
    def _is_final(payload: dict) -> bool:
        result = payload.get("result", {})
        results = result if isinstance(result, list) else [result]
        return any(
            utterance.get("definite", False)
            for item in results
            for utterance in item.get("utterances", [])
        )

    async def listen_async(
        self,
        device: int | str | None = None,
        speech_timeout: float | None = None,
        initial_audio: bytes = b"",
        audio_source: Callable[[int], bytes] | None = None,
    ) -> str:
        """Listen until BytePlus VAD finalizes one utterance."""
        frames = 16_000 * self.packet_ms // 1000
        sequence = 2
        text = ""
        pending_audio = bytearray(initial_audio)
        speech_started = bool(initial_audio)
        final_received = False
        voice_frames = 0
        grace_until = 0.0
        loop = asyncio.get_running_loop()
        last_voice_at = loop.time() if initial_audio else 0.0
        deadline = (
            loop.time() + speech_timeout
            if speech_timeout is not None
            else None
        )

        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(API_URL, headers=self._headers()) as socket:
                request = json.dumps(self._config()).encode()
                await socket.send_bytes(self._frame(1, 1, request))
                self._parse((await socket.receive()).data)

                microphone = None if audio_source else sd.RawInputStream(
                    device=device,
                    channels=1,
                    dtype="int16",
                    samplerate=16_000,
                    blocksize=frames,
                )
                if microphone:
                    microphone.start()
                try:
                    while True:
                        if pending_audio:
                            chunk = bytes(pending_audio[: frames * 2])
                            del pending_audio[: frames * 2]
                        else:
                            if audio_source:
                                chunk = await asyncio.to_thread(audio_source, frames)
                            else:
                                chunk, _overflowed = await asyncio.to_thread(
                                    microphone.read, frames
                                )
                        samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
                        rms = float(np.sqrt(np.mean(samples**2)))
                        voice_frames = voice_frames + 1 if rms > 500 else 0
                        if rms > 500:
                            last_voice_at = loop.time()
                            final_received = False
                        if voice_frames == 2:
                            grace_until = loop.time() + 2

                        await socket.send_bytes(self._frame(2, sequence, bytes(chunk)))
                        sequence += 1

                        while True:
                            try:
                                message = await socket.receive(timeout=0.01)
                            except asyncio.TimeoutError:
                                break
                            if message.type != aiohttp.WSMsgType.BINARY:
                                continue
                            payload = self._parse(message.data)
                            text = self._text(payload) or text
                            speech_started |= bool(text)
                            if self._is_final(payload):
                                final_received = True

                        if (
                            final_received
                            and not pending_audio
                            and loop.time() - last_voice_at >= 1.0
                        ):
                            await socket.send_bytes(self._frame(2, sequence, b"", True))
                            return text

                        if (
                            deadline is not None
                            and not speech_started
                            and loop.time() >= max(deadline, grace_until)
                        ):
                            await socket.send_bytes(self._frame(2, sequence, b"", True))
                            return ""
                finally:
                    if microphone:
                        microphone.stop()
                        microphone.close()

    def listen(
        self,
        device: int | str | None = None,
        speech_timeout: float | None = None,
        initial_audio: bytes = b"",
        audio_source: Callable[[int], bytes] | None = None,
    ) -> str:
        return asyncio.run(
            self.listen_async(device, speech_timeout, initial_audio, audio_source)
        )

    async def transcribe_async(self, path: str | Path) -> str:
        pcm = self._read_wav(path)
        packet_size = 16_000 * 2 * self.packet_ms // 1000
        final_text = ""
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(API_URL, headers=self._headers()) as socket:
                await socket.send_bytes(self._frame(1, 1, json.dumps(self._config()).encode()))
                self._parse((await socket.receive()).data)

                sequence = 2
                for offset in range(0, len(pcm), packet_size):
                    chunk = pcm[offset : offset + packet_size]
                    last = offset + packet_size >= len(pcm)
                    await socket.send_bytes(self._frame(2, sequence, chunk, last))
                    sequence += 1
                    await asyncio.sleep(self.packet_ms / 1000)

                    while True:
                        try:
                            message = await socket.receive(timeout=0.01)
                        except asyncio.TimeoutError:
                            break
                        if message.type == aiohttp.WSMsgType.BINARY:
                            final_text = self._text(self._parse(message.data)) or final_text

                async for message in socket:
                    if message.type != aiohttp.WSMsgType.BINARY:
                        break
                    payload = self._parse(message.data)
                    final_text = self._text(payload) or final_text
                    if message.data[1] & 2:
                        break
        return final_text

    @staticmethod
    def _text(payload: dict) -> str:
        result = payload.get("result", {})
        if isinstance(result, list):
            return " ".join(
                item.get("text", "").strip() for item in result
            ).strip()
        return result.get("text", "")

    def transcribe(self, path: str | Path) -> str:
        return asyncio.run(self.transcribe_async(path))


def demo1(wav_path: Path) -> None:
    print(BytePlusASRHelper().transcribe(wav_path))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", type=Path)
    args = parser.parse_args()
    demo1(args.wav)


if __name__ == "__main__":
    main()
