"""A small, bounded tool-calling loop (ReAct) with a structured final answer.

Why not a prebuilt agent? We want: a hard cap on iterations, every tool call captured for the
audit log, token usage per step, and a final structured answer that works the same on every
provider. The final call sends the evidence as plain text (not raw tool messages), which avoids
provider-specific tool-history quirks when switching between Gemini, OpenAI, Anthropic and Ollama.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import TypeVar, cast

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from .prompts import FINAL

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def add(self, msg) -> None:
        meta = getattr(msg, "usage_metadata", None) or {}
        self.prompt_tokens += int(meta.get("input_tokens", 0) or 0)
        self.completion_tokens += int(meta.get("output_tokens", 0) or 0)


@dataclass
class ToolCallRecord:
    tool_name: str
    arguments: dict
    result: dict | list | str
    success: bool
    latency_ms: int


@dataclass
class AgentTrace:
    usage: Usage = field(default_factory=Usage)
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    iterations: int = 0
    llm_calls: int = 0

    def results_of(self, tool_name: str) -> list:
        return [t.result for t in self.tool_calls if t.tool_name == tool_name and t.success]


def structured_call(model: BaseChatModel, schema: type[T], messages: list, trace: AgentTrace) -> T:
    trace.llm_calls += 1
    out = cast(dict, model.with_structured_output(schema, include_raw=True).invoke(messages))
    trace.usage.add(out.get("raw"))
    parsed = out.get("parsed")
    if parsed is None:
        raise ValueError(f"model did not return a valid {schema.__name__}: {out.get('parsing_error')}")
    return parsed if isinstance(parsed, schema) else schema.model_validate(parsed)


def run_tool_agent(model: BaseChatModel, tools: list[BaseTool], system: str, user: str,
                   schema: type[T], max_iterations: int) -> tuple[T, AgentTrace]:
    trace = AgentTrace()
    by_name = {t.name: t for t in tools}
    messages: list = [SystemMessage(system), HumanMessage(user)]
    bound = model.bind_tools(tools)
    last_text = ""

    for _ in range(max_iterations):
        trace.iterations += 1
        trace.llm_calls += 1
        ai: AIMessage = bound.invoke(messages)
        trace.usage.add(ai)
        messages.append(ai)
        if isinstance(ai.content, str):
            last_text = ai.content or last_text
        if not ai.tool_calls:
            break
        for tc in ai.tool_calls:
            start = time.perf_counter()
            tool = by_name.get(tc["name"])
            if tool is None:
                result, ok = {"error": f"unknown tool {tc['name']}"}, False
            else:
                result = tool.invoke(tc["args"])
                ok = not (isinstance(result, dict) and "error" in result)
            trace.tool_calls.append(ToolCallRecord(tc["name"], tc["args"], result, ok,
                                                   int((time.perf_counter() - start) * 1000)))
            messages.append(ToolMessage(json.dumps(result, default=str), tool_call_id=tc["id"], name=tc["name"]))

    evidence = "\n\n".join(
        f"[{t.tool_name}({json.dumps(t.arguments, default=str)})]\n{json.dumps(t.result, default=str)}"
        for t in trace.tool_calls) or "(no tool results)"
    final_msgs = [SystemMessage(system),
                  HumanMessage(f"{user}\n\n## Evidence from tools\n{evidence}\n\n## Your working notes\n"
                               f"{last_text or '(none)'}\n\n{FINAL}")]
    return structured_call(model, schema, final_msgs, trace), trace
