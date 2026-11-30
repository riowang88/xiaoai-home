"""Claude LLM provider for xiaozhi-esp32-server.

Drop this folder into ``core/providers/llm/claude/`` and select it with
``type: claude`` in the LLM section of the server config.

The rest of the server speaks the OpenAI chat format (``role: system/user/
assistant/tool``, ``tool_calls``), so this provider translates that dialogue
into Messages API requests and streams text back. Access to the API goes
through ``proxy`` when set; nothing else in the server is routed through it.
"""

import json
import os
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional

import anthropic
from anthropic import DefaultHttpxClient

from config.logger import setup_logging
from core.providers.llm.base import LLMProviderBase
from core.utils.util import check_model_key

TAG = __name__
logger = setup_logging()

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return str(content)


def _append(messages: List[Dict[str, Any]], role: str, blocks: List[Dict[str, Any]]):
    """The API wants strictly alternating roles, so merge consecutive turns."""
    blocks = [b for b in blocks if not (b.get("type") == "text" and not b["text"])]
    if not blocks:
        return
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": blocks})


def convert_dialogue(dialogue: List[Dict[str, Any]]):
    """OpenAI-format dialogue -> (system prompt, Messages API messages)."""
    system_parts: List[str] = []
    messages: List[Dict[str, Any]] = []
    for m in dialogue:
        role = m.get("role")
        if role == "system":
            system_parts.append(_text_of(m.get("content")))
        elif role == "assistant":
            blocks: List[Dict[str, Any]] = [
                {"type": "text", "text": _text_of(m.get("content"))}
            ]
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.get("id"),
                        "name": fn.get("name"),
                        "input": args if isinstance(args, dict) else {},
                    }
                )
            _append(messages, "assistant", blocks)
        elif role == "tool":
            _append(
                messages,
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": m.get("tool_call_id"),
                        "content": _text_of(m.get("content")),
                    }
                ],
            )
        else:
            _append(
                messages, "user", [{"type": "text", "text": _text_of(m.get("content"))}]
            )
    # The conversation has to open with a user turn.
    if messages and messages[0]["role"] != "user":
        messages.insert(0, {"role": "user", "content": [{"type": "text", "text": "你好"}]})
    return "\n\n".join(p for p in system_parts if p), messages


def convert_functions(functions: Optional[List[Dict[str, Any]]]):
    tools = []
    for f in functions or []:
        fn = f.get("function", f)
        tools.append(
            {
                "name": fn["name"],
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters")
                or {"type": "object", "properties": {}},
            }
        )
    return tools


class LLMProvider(LLMProviderBase):
    def __init__(self, config: Dict[str, Any]):
        self.model_name = config.get("model_name") or "claude-opus-5-5"
        self.api_key = config.get("api_key")
        key_file = config.get("api_key_file")
        if key_file and os.path.exists(key_file):
            with open(key_file, encoding="utf-8") as f:
                self.api_key = f.read().strip()
        self.max_tokens = int(config.get("max_tokens") or 1024)
        # Voice turns want short, fast answers; effort is the depth control.
        self.effort = config.get("effort") or "low"
        self.use_fallbacks = str(config.get("fallbacks", "true")).lower() != "false"

        model_key_msg = check_model_key("LLM", self.api_key)
        if model_key_msg:
            logger.bind(tag=TAG).error(model_key_msg)

        proxy = config.get("proxy") or None
        timeout = float(config.get("timeout") or 60)
        kwargs: Dict[str, Any] = {"api_key": self.api_key, "timeout": timeout}
        if config.get("base_url"):
            kwargs["base_url"] = config["base_url"]
        if proxy:
            kwargs["http_client"] = DefaultHttpxClient(proxy=proxy)
            logger.bind(tag=TAG).info(f"Claude 经代理访问: {proxy}")
        self.client = anthropic.Anthropic(**kwargs)

    def _request(self, dialogue, tools=None) -> Dict[str, Any]:
        system, messages = convert_dialogue(dialogue)
        params: Dict[str, Any] = {
            "model": self.model_name,
            "max_tokens": self.max_tokens,
            "messages": messages,
            "output_config": {"effort": self.effort},
        }
        if system:
            params["system"] = system
        if tools:
            params["tools"] = tools
        if self.use_fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def _stream(self, dialogue, tools=None) -> Iterator[Any]:
        params = self._request(dialogue, tools)
        try:
            with self.client.beta.messages.stream(**params) as stream:
                for text in stream.text_stream:
                    yield ("text", text)
                final = stream.get_final_message()
        except anthropic.RateLimitError as e:
            logger.bind(tag=TAG).error(f"Claude 限流: {e}")
            yield ("text", "请求太频繁了，请稍后再试。")
            return
        except anthropic.APIStatusError as e:
            logger.bind(tag=TAG).error(f"Claude 接口错误 {e.status_code}: {e}")
            yield ("text", "大模型服务出错了。")
            return
        except anthropic.APIConnectionError as e:
            logger.bind(tag=TAG).error(f"Claude 连接失败（检查代理）: {e}")
            yield ("text", "连不上大模型服务，请检查网络代理。")
            return

        if final.stop_reason == "refusal":
            logger.bind(tag=TAG).warning(f"Claude 拒答: {final.stop_details}")
            yield ("text", "这个问题我没法回答。")
            return
        calls = [b for b in final.content if b.type == "tool_use"]
        if calls:
            yield (
                "tools",
                [
                    SimpleNamespace(
                        id=b.id,
                        type="function",
                        function=SimpleNamespace(
                            name=b.name,
                            arguments=json.dumps(b.input, ensure_ascii=False),
                        ),
                    )
                    for b in calls
                ],
            )

    def response(self, session_id, dialogue, **kwargs):
        for kind, value in self._stream(dialogue):
            if kind == "text":
                yield value

    def response_with_functions(self, session_id, dialogue, functions=None):
        tools = convert_functions(functions)
        for kind, value in self._stream(dialogue, tools or None):
            if kind == "text":
                yield value, None
            else:
                yield None, value
