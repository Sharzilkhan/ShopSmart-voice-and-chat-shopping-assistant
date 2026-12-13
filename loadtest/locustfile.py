"""Locust load test for POST /rag/stream, with time-to-first-token as its own metric.

Run headless, 5 concurrent users for 60 s:
    locust -f loadtest/locustfile.py --headless -u 5 -r 5 -t 60s --host http://127.0.0.1:8000 --csv loadtest/results

Or with the web UI (http://localhost:8089):  locust -f loadtest/locustfile.py --host http://127.0.0.1:8000

Rows in the Locust table:
    TTFT (client)        request sent -> first token received by the client  (what a user feels)
    TTFT (server)        the pipeline's own ttft_s (retrieval + LLM first content token)
    retrieval (server)   embed + vector search
    LLM TTFT (server)    LLM call start -> first content token
    stream total         request sent -> last event
    POST /rag/stream     time until HTTP headers arrive (not the token time)
Durations in the table are milliseconds.
"""
import json
import logging
import os
import random
import time

import requests
from locust import HttpUser, between, events, task

log = logging.getLogger("rag-loadtest")
REQ_TIMEOUT = float(os.getenv("LOCUST_REQ_TIMEOUT", "60"))      # seconds; a stuck request becomes a failure
WARMUP_TIMEOUT = float(os.getenv("LOCUST_WARMUP_TIMEOUT", "600"))  # first request may download/load the model

QUESTIONS = [
    ("best wireless earbuds under 3000", {"max_price": 3000}),
    ("lightweight running shoes for men", {}),
    ("cheap smartphone with good battery", {"max_price": 12000}),
    ("air fryer for a small family", {}),
    ("laptop for coding and office work", {"category": "Laptops"}),
    ("noise cancelling headphones", {"category": "Audio"}),
    ("gaming laptop under 20000", {"max_price": 20000}),
    ("smart watch with heart rate", {}),
]


@events.test_start.add_listener
def warm_up(environment, **_):
    """Runs BEFORE the users start. The first /rag/stream call loads the embedding model (and may
    download it), which can take minutes and would make every simulated user hang. So: check the
    server, send one warm-up question, and only then start the measured test."""
    host = (environment.host or "").rstrip("/")

    def stop(msg):
        log.error(msg)
        environment.process_exit_code = 1
        if environment.runner:
            environment.runner.quit()

    try:
        requests.get(f"{host}/health", timeout=5).raise_for_status()
    except Exception as e:
        return stop(f"Server not reachable at {host} ({type(e).__name__}). Start it first: python -m uvicorn main:app --port 8000")

    log.info("Warming up (first request loads the embedding model, can take a while)...")
    t0 = time.perf_counter()
    try:
        with requests.post(f"{host}/rag/stream", json={"question": "wireless earbuds"}, stream=True,
                           timeout=WARMUP_TIMEOUT) as r:
            if r.status_code != 200:
                return stop(f"Warm-up failed: HTTP {r.status_code} {r.text[:200]}")
            for raw in r.iter_lines():
                if raw.startswith(b"data: "):
                    ev = json.loads(raw[6:])
                    if ev["type"] == "error":
                        return stop(f"Warm-up failed: {ev['message']} (is GROQ_API_KEY set in .env?)")
                    if ev["type"] == "done":
                        log.info("Warm-up done in %.1fs, first token %s s. Starting the measured test.",
                                 time.perf_counter() - t0, ev["timings"]["ttft_s"])
    except Exception as e:
        stop(f"Warm-up failed ({type(e).__name__}: {e}). Did you run `python ingest.py`?")


class ShopUser(HttpUser):
    wait_time = between(1, 3)   # think time between questions

    def _metric(self, name, ms, exc=None):
        self.environment.events.request.fire(
            request_type="SSE", name=name, response_time=ms, response_length=0,
            exception=exc, context={},
        )

    @task
    def ask(self):
        question, filters = random.choice(QUESTIONS)
        t0 = time.perf_counter()
        ttft_client = None
        done = None
        error = None

        with self.client.post(
            "/rag/stream", json={"question": question, **filters}, stream=True,
            catch_response=True, name="POST /rag/stream", timeout=REQ_TIMEOUT,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return
            try:
                for raw in resp.iter_lines():
                    if not raw or not raw.startswith(b"data: "):
                        continue
                    ev = json.loads(raw[6:])
                    if ev["type"] == "token" and ttft_client is None:
                        ttft_client = (time.perf_counter() - t0) * 1000
                    elif ev["type"] == "error":
                        error = ev["message"]
                    elif ev["type"] == "done":
                        done = ev
            except Exception as e:   # timeout / dropped connection mid-stream
                error = f"{type(e).__name__}"
            total_ms = (time.perf_counter() - t0) * 1000
            if error or done is None or ttft_client is None:
                resp.failure(error or "stream ended without tokens/done")
                return
            resp.success()

        t = done["timings"]
        self._metric("TTFT (client)", ttft_client)
        self._metric("stream total", total_ms)
        self._metric("TTFT (server)", t["ttft_s"] * 1000)
        self._metric("retrieval (server)", t["retrieval_s"] * 1000)
        if t["llm_ttft_s"] is not None:
            self._metric("LLM TTFT (server)", t["llm_ttft_s"] * 1000)