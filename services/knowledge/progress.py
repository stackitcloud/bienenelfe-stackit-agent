"""Request-local progress, sent using the event extension supported by our WebUI.

No model-produced status text and no partial, unvalidated code is published.
"""

import asyncio, contextvars, json, time, uuid
from contextlib import suppress
from fastapi.responses import StreamingResponse
from quality import as_sse

_emitter = contextvars.ContextVar("assistant_progress", default=None)


async def report(stage, **values):
    callback = _emitter.get()
    if callback is not None:
        await callback(stage, values)


def stream(payload, backend, snapshot, complete):
    settings = snapshot.settings.progress

    async def events():
        queue = asyncio.Queue(maxsize=32)
        started = time.monotonic()
        last = {"stage": "accepted", "description": settings.messages["accepted"]}
        request_id = uuid.uuid4().hex

        async def emit(stage, values):
            description = settings.messages[stage].format(**values)
            last.update(stage=stage, description=description)
            await queue.put((stage, description))

        async def worker():
            token = _emitter.set(emit)
            try:
                # Use the same non-streaming execution and checks. Only this
                # outer transport publishes progress and the final answer.
                result = await complete({**payload, "stream": False}, backend, snapshot)
                return json.loads(result.body)
            finally:
                _emitter.reset(token)

        def frame(stage, description, done=False):
            return (
                "data: "
                + json.dumps(
                    {
                        "event": {
                            "type": "status",
                            "data": {
                                "id": request_id,
                                "stage": stage,
                                "description": description,
                                "done": done,
                                "hidden": False,
                                "elapsed_seconds": round(time.monotonic() - started, 1),
                            },
                        }
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            )

        yield frame("accepted", last["description"])
        task = asyncio.create_task(worker())
        pending = None
        try:
            while not task.done() or not queue.empty():
                pending = asyncio.create_task(queue.get())
                ready, _ = await asyncio.wait(
                    {task, pending},
                    timeout=settings.heartbeat_seconds,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if pending in ready:
                    stage, description = pending.result()
                    yield frame(stage, description)
                else:
                    pending.cancel()
                    with suppress(asyncio.CancelledError):
                        await pending
                    if not task.done():
                        yield frame(
                            "waiting",
                            settings.messages["waiting"].format(
                                phase=last["description"], seconds=int(time.monotonic() - started)
                            ),
                        )
                pending = None
            answer = await task
            trace = answer.get("research_trace", {})
            stage = (
                "failed"
                if trace.get("error")
                else (
                    "draft"
                    if trace.get("validation")
                    and (
                        not trace["validation"].get("valid")
                        or trace["validation"].get("warning_count")
                    )
                    else "completed"
                )
            )
            yield frame(stage, settings.messages[stage], True)
            for chunk in as_sse(answer):
                yield chunk
        finally:
            # Browser disconnect/stop cancels generation and async network calls.
            # Already running public reads in worker threads finish independently.
            if pending is not None:
                pending.cancel()
                with suppress(asyncio.CancelledError):
                    await pending
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
