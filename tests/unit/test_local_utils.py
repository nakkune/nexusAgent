from __future__ import annotations

from nexus_agent.llm.local_utils import PromptToolCallFallback, ThinkTagStreamParser
from nexus_agent.llm.pricing import estimate_cost_usd


def test_think_tag_stream_parser_splits_across_chunk_boundaries():
    parser = ThinkTagStreamParser()
    chunks = ["<thi", "nk>먼저 ", "생각중</th", "ink>최종 ", "답변입니다."]
    collected: list[tuple[str, str]] = []
    for c in chunks:
        collected.extend(parser.feed(c))
    collected.extend(parser.flush())

    thinking = "".join(text for kind, text in collected if kind == "thinking_delta")
    answer = "".join(text for kind, text in collected if kind == "text_delta")
    assert thinking == "먼저 생각중"
    assert answer == "최종 답변입니다."


def test_prompt_tool_call_fallback_extracts_json():
    raw = '도구를 호출합니다.\n<tool_call>{"name": "workspace_fs__read_file", "arguments": {"rel_path": "README.md"}}</tool_call>'
    cleaned, calls = PromptToolCallFallback.extract_tool_calls(raw)
    assert cleaned == "도구를 호출합니다."
    assert len(calls) == 1
    assert calls[0].name == "workspace_fs__read_file"
    assert calls[0].arguments == {"rel_path": "README.md"}


def test_local_model_pricing_is_zero():
    assert estimate_cost_usd("qwen2.5:7b", 10000, 2000, is_local=True) == 0.0
    assert estimate_cost_usd("gpt-4.1", 1_000_000, 0, is_local=False) == 2.0


def test_openai_compat_and_ollama_provider_init():
    from nexus_agent.llm.ollama_provider import OllamaProvider
    from nexus_agent.llm.openai_compat import OpenAICompatibleProvider

    oai = OpenAICompatibleProvider(base_url="https://api.openai.com/v1", api_key="sk-test", timeout_seconds=120)
    ollama = OllamaProvider(base_url="http://localhost:11434/v1", timeout_seconds=240)
    assert oai.client is not None
    assert ollama.client is not None
