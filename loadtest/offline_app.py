"""Run the API OFFLINE (no HuggingFace download, no Groq key) for load-test plumbing checks.

  - embeddings: hashed bag-of-words stand-in (real ChromaDB, real filters, real retrieval code)
  - LLM: simulated stream (FAKE_LLM_TTFT / FAKE_LLM_TPS), RAG_LLM_BACKEND=fake

The retrieval numbers are therefore NOT representative of MiniLM and the TTFT is NOT representative
of Groq. For real numbers run:  uvicorn main:app --port 8000   with GROQ_API_KEY set.

Usage (from the project folder):  python loadtest/offline_app.py   -> http://127.0.0.1:8000
"""
import hashlib
import os
import re
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["RAG_LLM_BACKEND"] = "fake"


class FakeST:
    def __init__(self, *a, **k): pass
    def encode(self, items, **k):
        out = []
        for t in items:
            v = np.zeros(8192)
            for w in re.findall(r"[a-z0-9]+", str(t).lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 8192] += 1
            out.append(v / (np.linalg.norm(v) or 1))
        return np.array(out)


sys.modules["sentence_transformers"] = types.SimpleNamespace(SentenceTransformer=FakeST)

import config  # noqa: E402

tmp = Path(tempfile.mkdtemp())
config.CHROMA_DIR, config.LOG_DIR = tmp / "chroma", tmp / "logs"
config.SEARCH_MIN_SCORE = 0.05
import rag  # noqa: E402
rag.SEARCH_MIN_SCORE = 0.05
import ingest  # noqa: E402
print(ingest.ingest())

import uvicorn  # noqa: E402
from main import app  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8000")), log_level="warning")
