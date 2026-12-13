"""POST /rag/stream: retrieve-then-generate with token streaming (Server-Sent Events).

Events: retrieval, token (many), done. The `done` event carries the timings, including
ttft_s = request start -> first content token (the time-to-first-token you want to measure).
"""
import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from rag_pipeline import stream_rag

router = APIRouter()


class RagRequest(BaseModel):
    question: str
    max_price: float = 0
    min_price: float = 0
    category: str = ""
    brand: str = ""
    min_rating: float = 0
    history: list[dict] = Field(default_factory=list)


@router.post("/rag/stream")
async def rag_stream(body: RagRequest):
    filters = body.model_dump(exclude={"question", "history"})

    async def events():
        async for ev in stream_rag(body.question, filters, body.history):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )