"""Streaming RAG pipeline with time-to-first-token (TTFT) measurement.

    question -> embed -> ChromaDB (filters) -> context (product details)
             -> LLM (streamed) -> tokens ...

Unlike agent.py (tool-calling loop, no streaming), this is a straight retrieve-then-generate
pipeline. It yields events so a caller can show/speak tokens as they arrive:

    {"type": "retrieval", "products": [...], "seconds": 0.04}
    {"type": "token", "text": "..."}                 (many)
    {"type": "done", "timings": {...}, "backend": "groq"}

Timings (all measured from the moment the request reached the pipeline):
    retrieval_s        embed + vector search + filter re-check
    llm_first_chunk_s  start of LLM call -> first streamed chunk (may be "reasoning" for gpt-oss)
    llm_ttft_s         start of LLM call -> first CONTENT token (what the customer actually hears)
    ttft_s             request start -> first CONTENT token   <-- the number to watch
    total_s            request start -> stream finished

Backends (env RAG_LLM_BACKEND):
    groq (default)  real streaming through Groq (needs GROQ_API_KEY)
    fake            simulated LLM with fixed latency, for offline load tests only
                    (FAKE_LLM_TTFT seconds before first token, FAKE_LLM_TPS tokens/second)
"""
import asyncio
import os
import time
from typing import AsyncIterator

from catalog import product_detail
import config
from config import GROQ_MAX_TOKENS, GROQ_MODEL, REPLY_LANGUAGE
from logger_setup import get_logger, log_event

logger = get_logger()

NO_PRODUCT_MESSAGE = getattr(config, "NO_PRODUCT_MESSAGE", "No product found.")

RAG_SYSTEM = """You are a friendly voice shopping assistant. Your reply is read aloud.
Answer ONLY from the CONTEXT products below. Never invent products, prices, ratings or stock.
Reply in {language}. Short and conversational: no markdown, no bullets, no emojis, no product ids.
Mention at most 3 products with name, price (say "2,499 rupees") and one standout feature. End with a short question."""

_DONE = object()


def build_messages(question: str, products: list[dict], history: list[dict] | None = None) -> list[dict]:
    context = "\n\n".join(product_detail(p) for p in products)
    return [
        {"role": "system", "content": RAG_SYSTEM.format(language=REPLY_LANGUAGE)},
        *(history or [])[-6:],
        {"role": "user", "content": f"CONTEXT:\n{context}\n\nCUSTOMER QUESTION: {question}"},
    ]


# ------------------------------------------------------------------ LLM backends (sync iterators of (kind, text))
def _groq_stream(messages: list[dict]):
    from generator import _get_client

    stream = _get_client().chat.completions.create(
        model=GROQ_MODEL, messages=messages, max_tokens=GROQ_MAX_TOKENS, temperature=0.2, stream=True,
    )
    for chunk in stream:
        if not chunk.choices:
            continue
        d = chunk.choices[0].delta
        reasoning = getattr(d, "reasoning", None)
        if reasoning:
            yield "reasoning", reasoning
        if d.content:
            yield "content", d.content


def _fake_stream(messages: list[dict]):
    ttft = float(os.getenv("FAKE_LLM_TTFT", "0.35"))
    tps = float(os.getenv("FAKE_LLM_TPS", "200"))
    time.sleep(ttft)   # network + queue + prefill, like a real API
    text = ("Here are some good options from our catalogue. The first one is a popular pick with "
            "great reviews and a fair price. Would you like me to add it to your cart?")
    for word in text.split(" "):
        time.sleep(1 / tps)
        yield "content", word + " "


def _backend():
    name = os.getenv("RAG_LLM_BACKEND", "groq").lower()
    return name, (_fake_stream if name == "fake" else _groq_stream)


# ------------------------------------------------------------------ the pipeline
async def stream_rag(
    question: str, filters: dict | None = None, history: list[dict] | None = None,
) -> AsyncIterator[dict]:
    from rag import retrieve   # imported here so importing this module never loads the embedding model

    t0 = time.perf_counter()
    f = filters or {}
    backend_name, backend = _backend()

    # 1. RETRIEVE (embedding + Chroma are blocking -> run in a worker thread)
    r = await asyncio.to_thread(
        retrieve, question, f.get("max_price", 0), f.get("min_price", 0), f.get("category", ""),
        f.get("brand", ""), f.get("min_rating", 0), f.get("in_stock_only", True),
    )
    products = r["products"]
    t_retrieved = time.perf_counter()
    retrieval_s = t_retrieved - t0
    yield {"type": "retrieval", "seconds": round(retrieval_s, 4), "relaxed": r["relaxed"],
           "products": [{"id": p["id"], "name": p["name"], "price": p["price"], "score": p["score"]} for p in products]}

    # strict mode, same as the agent: nothing in the catalogue -> fixed sentence, no LLM call
    if not products:
        total = time.perf_counter() - t0
        yield {"type": "token", "text": NO_PRODUCT_MESSAGE}
        yield {"type": "done", "backend": "none", "timings": {
            "retrieval_s": round(retrieval_s, 4), "llm_first_chunk_s": None, "llm_ttft_s": None,
            "ttft_s": round(total, 4), "total_s": round(total, 4)}}
        return

    # 2. GENERATE (sync SDK stream in a thread, tokens handed to the event loop through a queue)
    messages = build_messages(question, products, history)
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    t_llm = time.perf_counter()

    def pump():
        try:
            for item in backend(messages):
                loop.call_soon_threadsafe(q.put_nowait, item)
            loop.call_soon_threadsafe(q.put_nowait, _DONE)
        except Exception as e:  # surface the failure to the consumer
            loop.call_soon_threadsafe(q.put_nowait, e)

    pump_task = asyncio.create_task(asyncio.to_thread(pump))
    first_chunk = first_content = None
    text_parts: list[str] = []
    try:
        while True:
            item = await q.get()
            if item is _DONE:
                break
            if isinstance(item, Exception):
                yield {"type": "error", "message": f"{type(item).__name__}: {item}"}
                break
            kind, text = item
            now = time.perf_counter()
            if first_chunk is None:
                first_chunk = now
            if kind == "content":
                if first_content is None:
                    first_content = now
                text_parts.append(text)
                yield {"type": "token", "text": text}
    finally:
        await pump_task

    t_end = time.perf_counter()
    timings = {
        "retrieval_s": round(retrieval_s, 4),
        "llm_first_chunk_s": round(first_chunk - t_llm, 4) if first_chunk else None,
        "llm_ttft_s": round(first_content - t_llm, 4) if first_content else None,
        "ttft_s": round(first_content - t0, 4) if first_content else None,
        "total_s": round(t_end - t0, 4),
    }
    log_event(logger, "RAG stream timing", question=question, backend=backend_name,
              chars=len("".join(text_parts)), **timings)
    yield {"type": "done", "backend": backend_name, "timings": timings}
