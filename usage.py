"""Records every paid API call to logs/usage.jsonl, so usage_report.py can show how many calls were made and what they cost.

What is recorded (one JSON line each):
  groq_llm      one chat-model call            input_tokens, output_tokens, purpose
  groq_whisper  one speech-to-text call        audio_seconds, model, estimated
  serpapi       one successful web search      query
  shop_turn     one customer message handled   tool_calls   (used for "cost per customer message")

Free things are not recorded: local embeddings (MiniLM/CLIP), ChromaDB, offline text-to-speech, SMTP email.
The web app and the MCP server are separate programs but append to the same file; each line is written in a
single short append, so lines do not get mixed up. Recording never raises: a logging problem can't break a chat.
"""
import json
import threading
from datetime import datetime

import config

_lock = threading.Lock()


def record(api: str, **fields):
    """api: 'groq_llm' | 'groq_whisper' | 'serpapi' | 'shop_turn'."""
    try:
        config.USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        row = {"time": datetime.now().isoformat(timespec="seconds"), "api": api, **fields}
        line = json.dumps(row, ensure_ascii=False) + "\n"
        with _lock, open(config.USAGE_LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def record_llm(resp, purpose: str):
    """Call right after a Groq chat completion. Saves the token counts Groq reports."""
    u = getattr(resp, "usage", None)
    record(
        "groq_llm",
        purpose=purpose,
        input_tokens=getattr(u, "prompt_tokens", 0) or 0,
        output_tokens=getattr(u, "completion_tokens", 0) or 0,
    )