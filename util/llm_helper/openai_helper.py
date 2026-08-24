"""Small OpenAI chat helper with bounded memory and function tools."""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI


BASE_DIR = Path(__file__).resolve().parents[2]


class OpenAIHelper:
    def __init__(
        self,
        model: str = "gpt-5.5",
        memory_turns: int = 10,
        register_default_tools: bool = True,
    ) -> None:
        load_dotenv(BASE_DIR / ".env")
        self.client = OpenAI()
        self.model = model
        self.memory = deque(maxlen=memory_turns)
        path = BASE_DIR / "util" / "llm_helper" / "prompt.md"
        self.prompt = path.read_text(encoding="utf-8").strip()
        self._tool_schemas: list[dict[str, Any]] = []
        self._tool_functions: dict[str, Callable[..., Any]] = {}
        self._wait_message_index = 0
        if register_default_tools:
            from util.llm_helper.tools import DEFAULT_TOOLS

            for schema, function in DEFAULT_TOOLS:
                self.add_tool(schema, function)

    def add_tool(
        self,
        schema: dict[str, Any],
        function: Callable[..., Any],
    ) -> None:
        """Register an OpenAI function schema and the Python function that runs it."""
        self._tool_schemas.append(schema)
        self._tool_functions[schema["name"]] = function

    def clear_memory(self) -> None:
        self.memory.clear()

    def add_context(self, context: str) -> None:
        self.prompt = f"{self.prompt}\n\n{context.strip()}"

    def _conversation(self, message: str) -> list[Any]:
        conversation: list[Any] = []
        for user_text, assistant_text in self.memory:
            conversation.extend(
                [
                    {"role": "user", "content": user_text},
                    {"role": "assistant", "content": assistant_text},
                ]
            )
        conversation.append({"role": "user", "content": message})
        return conversation

    def _add_tool_outputs(self, conversation: list[Any], response: Any) -> bool:
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            return False
        conversation.extend(response.output)
        for call in calls:
            try:
                result = self._tool_functions[call.name](**json.loads(call.arguments))
            except Exception as error:
                result = {"error": str(error)}
            conversation.append(
                {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": json.dumps(result, ensure_ascii=False),
                }
            )
        return True

    def _waiting_sentence(self, message: str) -> str:
        chinese = bool(re.search(r"[\u4e00-\u9fff]", message))
        choices = (
            [
                "请稍等，我帮您查一下。",
                "请稍候，让我确认一下。",
                "请稍等片刻，我来查看最新信息。",
            ]
            if chinese
            else [
                "Please wait a moment while I check that for you.",
                "One moment, please, while I look into that.",
                "Please wait while I find the latest information for you.",
            ]
        )
        sentence = choices[self._wait_message_index % len(choices)]
        self._wait_message_index += 1
        return sentence

    @staticmethod
    def _has_waiting_phrase(text: str, message: str) -> bool:
        if re.search(r"[\u4e00-\u9fff]", message):
            return "请稍等" in text or "请稍候" in text
        text = text.lower()
        return "please wait" in text or "one moment" in text

    def chat(self, message: str) -> str:
        conversation = self._conversation(message)
        while True:
            response = self.client.responses.create(
                model=self.model,
                instructions=self.prompt,
                input=conversation,
                tools=self._tool_schemas,
                tool_choice="auto",
            )
            if not self._add_tool_outputs(conversation, response):
                answer = response.output_text
                self.memory.append((message, answer))
                return answer

    def stream_sentence(
        self,
        message: str,
        stop_event: Event | None = None,
    ) -> Iterator[str]:
        """Yield complete sentences as they arrive, ready to send to TTS."""
        conversation = self._conversation(message)
        answer = ""
        waiting_announced = False

        def keep(sentence: str) -> bool:
            nonlocal waiting_announced
            if not self._has_waiting_phrase(sentence, message):
                return True
            if waiting_announced:
                return False
            waiting_announced = True
            return True

        def remember(sentence: str) -> None:
            nonlocal answer
            answer = f"{answer} {sentence}".strip()

        while True:
            buffer = ""
            completed_response = None
            stream = self.client.responses.create(
                model=self.model,
                instructions=self.prompt,
                input=conversation,
                tools=self._tool_schemas,
                tool_choice="auto",
                stream=True,
            )

            for event in stream:
                if stop_event and stop_event.is_set():
                    stream.close()
                    return
                if event.type == "response.output_text.delta":
                    buffer += event.delta
                    while match := re.match(
                        r'^(.+?(?:(?<!\d)\.(?=["\'”’）)]*\s)|[!?。！？])'
                        r'["\'”’）)]*\s*)',
                        buffer,
                        re.S,
                    ):
                        sentence = match.group(1).strip()
                        buffer = buffer[match.end() :]
                        if sentence and keep(sentence):
                            remember(sentence)
                            yield sentence
                elif event.type == "response.completed":
                    completed_response = event.response

            if completed_response is None:
                raise RuntimeError("OpenAI stream ended before response.completed")
            has_tool_call = any(
                item.type == "function_call" for item in completed_response.output
            )
            if has_tool_call and buffer.strip():
                sentence = buffer.strip()
                if keep(sentence):
                    remember(sentence)
                    yield sentence
                buffer = ""
            if has_tool_call and not waiting_announced:
                waiting_sentence = self._waiting_sentence(message)
                waiting_announced = True
                remember(waiting_sentence)
                yield waiting_sentence
            if self._add_tool_outputs(conversation, completed_response):
                continue
            if buffer.strip():
                sentence = buffer.strip()
                if keep(sentence):
                    remember(sentence)
                    yield sentence
            self.memory.append((message, answer))
            return


def main() -> None:
    llm = OpenAIHelper()
    print("Chat started. Type 'quit' to stop.")
    while (message := input("You: ").strip()).lower() not in {"quit", "exit"}:
        if message:
            for sentence in llm.stream_sentence(message):
                print("Assistant:", sentence)


if __name__ == "__main__":
    main()
