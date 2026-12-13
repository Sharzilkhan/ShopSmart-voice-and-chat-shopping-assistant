"""The shopping agent: a Groq LLM that decides which MCP tool to call.

    customer text -> LLM --(tool call)--> MCP server (search_products, add_to_cart, ...)
                      ^                          |
                      +------ tool result -------+   ... repeat until the LLM answers in plain text

This is the 'generation' half of RAG: the LLM only sees products returned by the tools,
and the system prompt forbids inventing anything else.
"""
import asyncio
import json
import re
import socket
import time
from urllib.parse import urlparse
from contextlib import AsyncExitStack

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from config import (
    AGENT_MAX_STEPS, ALLOW_WEB_SEARCH, GROQ_MAX_TOKENS, GROQ_MODEL, MAX_HISTORY_TURNS, MCP_URL,
    NO_PRODUCT_MESSAGE, REPLY_LANGUAGE, SYSTEM_PROMPT,
)
from generator import _get_client
from usage import record, record_llm
from logger_setup import get_logger, log_event

logger = get_logger()

_ITEM = re.compile(r"^\d+\. \[([^\]]+)\] ([^|]+?) \|", re.M)  # "1. [P012] Name |" from product_line()


def _shown_ids(tool_outputs: list[tuple[str, str]]) -> list[str]:
    """Product ids from the LAST search/compare, in order, so the web UI can show them as cards."""
    for name, text in reversed(tool_outputs):
        if name in {"search_products", "compare_products"}:
            ids = re.findall(r"\[([^\]]+)\] [^|]+? \|", text)
            if ids:
                return list(dict.fromkeys(ids))
    return []


def _nothing_found(tool_outputs: list[tuple[str, str]]) -> bool:
    """True when the latest catalogue lookup found nothing (the dataset has no answer)."""
    for name, text in reversed(tool_outputs):
        if name in {"search_products", "get_product_details", "compare_products"}:
            return text.startswith(("NO_MATCH", "NOT_FOUND"))
    return False


class MCPUnavailable(RuntimeError):
    pass


def _shown_note(tool_outputs: list[tuple[str, str]]) -> str:
    """Remember the products from the LAST search/compare, so 'add the second one' works next turn.
    Added to the saved history only (never printed or spoken)."""
    for name, text in reversed(tool_outputs):
        if name in {"search_products", "compare_products"}:
            items = [f"{i}. {pid} {title.strip()}" for i, (pid, title) in enumerate(_ITEM.findall(text), 1)]
            if not items and name == "compare_products":
                items = [f"{pid} {title.strip()}" for pid, title in re.findall(r"\[([^\]]+)\] ([^|]+?) \|", text)]
            if items:
                return " (Products I showed: " + "; ".join(items) + ")"
    return ""


class ShopAgent:
    """Use as:  async with ShopAgent() as agent:  result = await agent.ask("cheap earbuds", history)"""

    def __init__(self, url: str = MCP_URL):
        self.url = url
        self.system = SYSTEM_PROMPT.format(language=REPLY_LANGUAGE)
        self.tools: list[dict] = []
        self.session: ClientSession | None = None
        self._stack = AsyncExitStack()

    def _preflight(self):
        """Fast, readable failure when the server simply isn't running."""
        u = urlparse(self.url)
        try:
            socket.create_connection((u.hostname, u.port or 80), timeout=2).close()
        except OSError as e:
            raise MCPUnavailable(
                f"Cannot reach the MCP server at {self.url} ({type(e).__name__}). "
                "Start it first:  python mcp_server.py"
            ) from e

    async def __aenter__(self):
        self._preflight()
        try:
            read, write, _ = await self._stack.enter_async_context(streamablehttp_client(self.url))
            self.session = await self._stack.enter_async_context(ClientSession(read, write))
            await self.session.initialize()
            listed = await self.session.list_tools()
        except BaseException as e:
            try:
                await self._stack.aclose()
            except Exception:
                pass  # cleanup of a connection that never opened can raise its own errors
            task = asyncio.current_task()
            externally_cancelled = isinstance(e, asyncio.CancelledError) and task and getattr(task, "cancelling", lambda: 0)()
            if isinstance(e, (KeyboardInterrupt, SystemExit)) or externally_cancelled:
                raise
            raise MCPUnavailable(
                f"Cannot reach the MCP server at {self.url} ({type(e).__name__}). "
                "Start it first:  python mcp_server.py"
            ) from e
        # MCP tool definitions -> the function-calling format the LLM expects
        self.tools = [
            {"type": "function", "function": {
                "name": t.name, "description": t.description or "", "parameters": t.inputSchema}}
            for t in listed.tools
            if ALLOW_WEB_SEARCH or t.name != "search_web"
        ]
        log_event(logger, "Agent connected", url=self.url, tools=[t["function"]["name"] for t in self.tools])
        return self

    async def __aexit__(self, *exc):
        await self._stack.aclose()

    async def _call_tool(self, name: str, args: dict) -> str:
        try:
            result = await self.session.call_tool(name, args)
            return "\n".join(c.text for c in result.content if getattr(c, "text", None)) or "(no output)"
        except Exception as e:  # let the LLM see the problem and retry with better arguments
            return f"Error: tool {name} failed ({type(e).__name__}: {e})"

    async def ask(self, question: str, history: list[dict] | None = None) -> dict:
        """Returns {"answer", "tools_used", "product_ids", "cart_changed", "history_entries", "timings"}.
        history_entries are the two messages to append to your history."""
        t0 = time.perf_counter()
        messages = [
            {"role": "system", "content": self.system},
            *(history or [])[-2 * MAX_HISTORY_TURNS:],
            {"role": "user", "content": question},
        ]
        tools_used: list[str] = []
        outputs: list[tuple[str, str]] = []
        llm_seconds = 0.0
        answer = ""

        for _ in range(AGENT_MAX_STEPS):
            t = time.perf_counter()
            resp = await asyncio.to_thread(
                _get_client().chat.completions.create,
                model=GROQ_MODEL, messages=messages, tools=self.tools, tool_choice="auto",
                max_tokens=GROQ_MAX_TOKENS, temperature=0.2,
            )
            llm_seconds += time.perf_counter() - t
            record_llm(resp, "agent")
            msg = resp.choices[0].message

            if not msg.tool_calls:
                answer = (msg.content or "").strip()
                break

            messages.append({
                "role": "assistant", "content": msg.content or "",
                "tool_calls": [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                    for c in msg.tool_calls
                ],
            })
            for call in msg.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}") or {}
                except json.JSONDecodeError:
                    args = {}
                text = await self._call_tool(call.function.name, args)
                tools_used.append(call.function.name)
                outputs.append((call.function.name, text))
                log_event(logger, "Tool called", tool=call.function.name, args=args, result_chars=len(text))
                messages.append({"role": "tool", "tool_call_id": call.id, "content": text})

        if not answer:
            answer = "Sorry, I couldn't finish that. Could you say it again?"
        no_product = _nothing_found(outputs)
        if no_product:   # strict: nothing in the catalogue -> only this sentence, no cards
            answer = NO_PRODUCT_MESSAGE

        total = round(time.perf_counter() - t0, 3)
        timings = {
            "llm_seconds": round(llm_seconds, 3),
            "tools_seconds": round(total - llm_seconds, 3),
            "total_seconds": total,
        }
        record("shop_turn", tool_calls=len(tools_used))
        log_event(logger, "Answer timing", question=question, tools=tools_used, **timings)
        return {
            "answer": answer,
            "tools_used": tools_used,
            "product_ids": [] if no_product else _shown_ids(outputs),
            "cart_changed": any(t in {"add_to_cart", "remove_from_cart"} for t in tools_used),
            "history_entries": [
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer + ("" if no_product else _shown_note(outputs))},
            ],
            "timings": timings,
        }