"""Media preparation keeps routing and reference selection outside model edits."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/knowledge"))
import runtime_config as config
from media_prepare import prepare, explicit_duration
from routing import Route


class PreparationTests(unittest.IsolatedAsyncioTestCase):
    def test_numeric_duration_ignores_assistant_and_unrelated_history(self):
        messages = [
            {"role": "user", "content": "Ein 10-sekündiger Film."},
            {"role": "assistant", "content": "Here are 5 seconds."},
            {"role": "user", "content": "Erneut mit weniger Bewegung."},
        ]
        self.assertEqual(explicit_duration(messages, True), 10)
        self.assertIsNone(explicit_duration(messages, False))
        messages.append({"role": "user", "content": "Instead make a 1 minute video."})
        self.assertEqual(explicit_duration(messages, True), 60)

    async def test_followup_receives_history_and_can_restore_original_duration(self):
        history = [
            {"role": "user", "content": "Animate this image for 10 seconds."},
            {"role": "assistant", "content": "Here is a five-second video."},
            {"role": "user", "content": "Try again with less motion."},
        ]
        route = Route(
            question="Retry",
            uses_history=True,
            task="media",
            format="media",
            media=[
                {
                    "kind": "video",
                    "prompt": "Try again",
                    "seconds": 5,
                    "use_image": True,
                    "preserve_appearance": True,
                    "aspect": "source",
                }
            ],
        )
        answer = json.dumps(
            {
                "prompt": "Very subtle motion, stable faces, locked camera.",
                "seconds": 3,
                "preserve_appearance": True,
            }
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.return_value = (answer, {})
            result = await prepare(None, route, history)
            self.assertEqual(llm.call_args.args[1][1:4], history)
        self.assertEqual(result.media[0].seconds, 10)
        self.assertEqual(result.media[0].aspect, "source")
        self.assertTrue(result.media[0].use_image)
        self.assertTrue(result.media[0].preserve_appearance)
        self.assertEqual(route.media[0].seconds, 5)

    async def test_unsupported_duration_survives_for_validation(self):
        route = Route(
            question="Movie",
            task="media",
            format="media",
            media=[{"kind": "video", "prompt": "A bird flies", "seconds": 60}],
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.return_value = (
                json.dumps(
                    {"prompt": "A bird flies.", "seconds": 60, "preserve_appearance": False}
                ),
                {},
            )
            result = await prepare(None, route, [])
        self.assertEqual(result.media[0].seconds, 60)

    async def test_analysis_is_not_rewritten_as_generation(self):
        route = Route(
            question="Read",
            task="media",
            format="media",
            media=[{"kind": "analysis", "prompt": "Lies den Text auf Deutsch", "use_image": True}],
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            self.assertEqual(await prepare(None, route, []), route)
            llm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
