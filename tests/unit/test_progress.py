"""Transport tests: real async SSE, isolated requests, cancellation and last result."""

import asyncio, json, sys, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
import progress
from runtime_config import Progress


def result(content="Final checked answer", trace=None):
    return JSONResponse(
        {
            "id": "test",
            "created": 1,
            "model": "STACKIT-Assistent",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "research_trace": trace or {},
        }
    )


def snapshot():
    return SimpleNamespace(settings=SimpleNamespace(progress=Progress()))


def decode(frame):
    return json.loads(frame[6:]) if frame.startswith("data: ") and "[DONE]" not in frame else None


class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_first_status_arrives_before_slow_work(self):
        gate = asyncio.Event()

        async def complete(*args):
            await gate.wait()
            return result()

        response = progress.stream({}, None, snapshot(), complete)
        it = response.body_iterator
        frame = await asyncio.wait_for(anext(it), 0.1)
        self.assertEqual(decode(frame)["event"]["data"]["stage"], "accepted")

        # Start the worker, then prove a phase is visible before completion.
        async def worker(*args):
            await progress.report("planning")
            await gate.wait()
            return result()

        await it.aclose()
        response = progress.stream({}, None, snapshot(), worker)
        it = response.body_iterator
        await anext(it)
        frame = await asyncio.wait_for(anext(it), 0.1)
        self.assertEqual(decode(frame)["event"]["data"]["stage"], "planning")
        gate.set()
        frames = [f async for f in it]
        self.assertTrue(any("Final checked answer" in f for f in frames))

    async def test_final_answer_only_after_validation(self):
        async def complete(*args):
            await progress.report("generating")
            await progress.report("validating")
            return result()

        frames = [
            decode(f) async for f in progress.stream({}, None, snapshot(), complete).body_iterator
        ]
        stages = [f["event"]["data"]["stage"] for f in frames if f and "event" in f]
        self.assertEqual(stages, ["accepted", "generating", "validating", "completed"])
        content_index = next(
            i
            for i, f in enumerate(frames)
            if f and f.get("choices") and f["choices"][0].get("delta", {}).get("content")
        )
        self.assertGreater(
            content_index,
            next(
                i
                for i, f in enumerate(frames)
                if f and f.get("event", {}).get("data", {}).get("stage") == "completed"
            ),
        )

    async def test_error_closes_status_and_stream(self):
        async def complete(*args):
            return result("Error", {"error": "TimeoutError"})

        frames = [f async for f in progress.stream({}, None, snapshot(), complete).body_iterator]
        self.assertTrue(any('"stage": "failed"' in f and '"done": true' in f for f in frames))
        self.assertEqual(frames[-1], "data: [DONE]\n\n")

    async def test_disconnect_cancels_worker(self):
        cancelled = asyncio.Event()

        async def complete(*args):
            try:
                await progress.report("planning")
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        it = progress.stream({}, None, snapshot(), complete).body_iterator
        await anext(it)
        await anext(it)
        await it.aclose()
        self.assertTrue(cancelled.is_set())

    async def test_concurrent_requests_do_not_mix(self):
        async def run(count):
            async def complete(*args):
                await asyncio.sleep(0.005)
                await progress.report("evidence", count=count)
                return result(str(count))

            return [
                decode(f)
                async for f in progress.stream({}, None, snapshot(), complete).body_iterator
            ]

        a, b = await asyncio.gather(run(3), run(7))
        sa = [f["event"]["data"] for f in a if f and "event" in f]
        sb = [f["event"]["data"] for f in b if f and "event" in f]
        self.assertNotEqual(sa[0]["id"], sb[0]["id"])
        self.assertIn("3 sources", sa[1]["description"])
        self.assertIn("7 sources", sb[1]["description"])

    async def test_heartbeat_does_not_claim_fake_progress(self):
        snap = snapshot()
        snap.settings.progress = snap.settings.progress.model_copy(
            update={"heartbeat_seconds": 0.01}
        )

        async def complete(*args):
            await asyncio.sleep(0.03)
            return result()

        frames = [decode(f) async for f in progress.stream({}, None, snap, complete).body_iterator]
        waits = [
            f["event"]["data"]
            for f in frames
            if f and f.get("event", {}).get("data", {}).get("stage") == "waiting"
        ]
        self.assertTrue(waits)
        self.assertTrue(all("Still working" in w["description"] for w in waits))

    def test_unsafe_placeholders_rejected(self):
        for field in ("{phase.__class__}", "{seconds:10000000}", "{phase!r}"):
            messages = Progress().messages.copy()
            messages["waiting"] = field
            with self.assertRaises(ValueError):
                Progress(messages=messages)

    def test_missing_stage_rejected(self):
        with self.assertRaises(ValueError):
            Progress(messages={"accepted": "Hello"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
