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


AUDIO_EMPTY = dict(
    speech_text="",
    speech_language="Auto",
    speech_voice="Ryan",
    speech_style="",
    music_prompt="",
    music_lyrics="",
)


class PreparationTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_images_receive_visual_preparation(self):
        route = Route(
            question="Draw a scene",
            task="media",
            format="media",
            media=[{"kind": "image", "prompt": "Draft scene"}],
        )
        prepared = {
            "prompt": "A concrete visual description in English.",
            "seconds": 3,
            "preserve_appearance": False,
            **AUDIO_EMPTY,
        }
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch(
                "orchestrator.llm", new_callable=AsyncMock, return_value=(json.dumps(prepared), {})
            ) as llm,
        ):
            result = await prepare(None, route, [{"role": "user", "content": "Draw a scene"}])
        llm.assert_awaited_once()
        self.assertEqual(result.media[0].prompt, prepared["prompt"])
        self.assertEqual(result.media[0].kind, "image")

    async def test_prepared_audio_components_are_selected_before_dispatch(self):
        from orchestrator import run
        from types import SimpleNamespace

        route = Route(
            question="Video with audio",
            task="media",
            format="media",
            media=[{"kind": "video", "prompt": "A boat", "seconds": 3}],
        )
        prepared = route.model_copy(deep=True)
        prepared.media[0].speech_text = "Welcome aboard."
        prepared.media[0].music_prompt = "Quiet piano"

        async def dispatch(payload, final_route, trace, backend):
            self.assertIsNotNone(config.capability("video_generation"))
            self.assertIsNotNone(config.capability("speech_generation"))
            self.assertIsNotNone(config.capability("music_generation"))
            self.assertIsNone(config.capability("web_research"))
            self.assertEqual(
                set(trace["plugins"]), {"video-generation", "speech-generation", "music-generation"}
            )
            return final_route

        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch(
                "orchestrator.llm",
                new_callable=AsyncMock,
                return_value=(route.model_dump_json(), {}),
            ),
            patch("media_prepare.prepare", new_callable=AsyncMock, return_value=prepared),
            patch("media_client.generate", side_effect=dispatch),
        ):
            result = await run(
                {"messages": [{"role": "user", "content": "Video with audio"}]}, SimpleNamespace()
            )
        self.assertEqual(result, prepared)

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
                **AUDIO_EMPTY,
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
            media=[{"kind": "video", "prompt": "A bird flies", "seconds": 120}],
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.return_value = (
                json.dumps(
                    {
                        "prompt": "A bird flies.",
                        "seconds": 120,
                        "preserve_appearance": False,
                        **AUDIO_EMPTY,
                    }
                ),
                {},
            )
            result = await prepare(None, route, [])
        self.assertEqual(result.media[0].seconds, 120)

    async def test_video_audio_stays_one_operation_and_preserves_spoken_language(self):
        route = Route(
            question="Narrate",
            task="media",
            format="media",
            media=[{"kind": "video", "prompt": "Use this video", "use_video": True, "seconds": 3}],
        )
        fields = {
            **AUDIO_EMPTY,
            "speech_text": "Willkommen in unserer Sporthalle.",
            "speech_language": "German",
            "music_prompt": "Quiet acoustic guitar",
        }
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.return_value = (
                json.dumps(
                    {
                        "prompt": "Keep existing video",
                        "seconds": 3,
                        "preserve_appearance": False,
                        **fields,
                    }
                ),
                {},
            )
            value = await prepare(
                None,
                route,
                [
                    {
                        "role": "user",
                        "content": "Vertone das Video mit Musik und diesem Text: Willkommen in unserer Sporthalle.",
                    }
                ],
            )
        self.assertEqual(len(value.media), 1)
        self.assertTrue(value.media[0].use_video)
        self.assertEqual(value.media[0].speech_text, fields["speech_text"])
        self.assertEqual(value.media[0].music_prompt, fields["music_prompt"])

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
