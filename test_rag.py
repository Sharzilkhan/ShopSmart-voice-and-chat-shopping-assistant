import asyncio
from rag_pipeline import stream_rag

async def main():
    async for ev in stream_rag("best earbuds under 3000", {"max_price": 3000}):
        print(ev)

asyncio.run(main())
