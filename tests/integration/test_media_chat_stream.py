import asyncio, json, os, time
from pathlib import Path
import httpx


async def main():
    start = time.monotonic()
    stages = []
    answer = ""
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=60)) as client:
        async with client.stream(
            "POST",
            "http://127.0.0.1:8090/v1/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]},
            json={
                "model": "STACKIT-Assistent",
                "stream": True,
                "messages": [
                    {
                        "role": "user",
                        "content": "Erzeuge ein fotorealistisches Bild im Querformat: Ein Bienenelfe vor einer blauen Blume.",
                    }
                ],
            },
        ) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                data = json.loads(line[6:])
                if data.get("event", {}).get("type") == "status":
                    s = data["event"]["data"]
                    stages.append(s["stage"])
                    if s["stage"] != "waiting":
                        print(
                            json.dumps(
                                {
                                    "stage": s["stage"],
                                    "seconds": round(time.monotonic() - start, 2),
                                    "description": s["description"],
                                },
                                ensure_ascii=False,
                            ),
                            flush=True,
                        )
                for choice in data.get("choices", []):
                    answer += choice.get("delta", {}).get("content", "") or ""
    assert "media" in stages and stages[-1] == "completed", stages
    assert "![Generated image]" in answer and "Download image" in answer, answer[:200]
    Path("/tmp/media-stream-answer.txt").write_text(answer)
    print(
        json.dumps(
            {"passed": True, "seconds": round(time.monotonic() - start, 2), "stages": stages}
        ),
        flush=True,
    )


asyncio.run(main())
