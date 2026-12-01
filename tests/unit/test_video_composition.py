"""Composition controls preserve requested duration and remain capability-scoped."""

import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services/knowledge"), str(ROOT / "services/media")]
import runtime_config as config
from routing import Route, selection
from media_prepare import prepare
from video_sequence import plan_frames


class CompositionTests(unittest.IsolatedAsyncioTestCase):
    def test_invalid_fade_configuration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "fade must be shorter"):
            config.VideoComposition(clip_seconds=1, fade_seconds=1)

    def test_frame_budget_includes_overlap_without_shortening(self):
        for fps in (16, 24):
            frames, overlap = plan_frames(12, 2, fps, 10, "fade", 0.5)
            self.assertEqual(sum(frames) - overlap, 12 * fps)
            self.assertLessEqual(max(frames), 10 * fps)
            self.assertEqual(plan_frames(60, 6, fps, 10, "cut", 0.5)[0], [10 * fps] * 6)
            with self.assertRaises(ValueError):
                plan_frames(60, 6, fps, 10, "fade", 0.5)
            frames, overlap = plan_frames(60, 7, fps, 10, "fade", 0.5)
            self.assertEqual(sum(frames) - 6 * overlap, 60 * fps)

    def test_failed_later_scene_does_not_publish_a_partial_film(self):
        from video_sequence import run_sequence

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            job = dict(
                kind="video",
                seconds=12,
                scenes=["A boat moves left", "A boat moves right"],
                transition="cut",
                continuity="scenes",
                seed=42,
                input_count=0,
            )
            settings = {
                "video_sequence": {"fade_seconds": 0.5},
                "video": {"fps": 24, "max_seconds": 10},
            }

            def child(command, **kwargs):
                path = Path(command[-1])
                failed = path.name == "scene-02"
                if not failed:
                    (path / "result.json").write_text(json.dumps({"fps": 24}))
                    (path / "result.mp4").write_bytes(b"first scene only")
                return SimpleNamespace(poll=lambda: int(failed), returncode=int(failed))

            with patch("video_sequence.subprocess.Popen", side_effect=child):
                with self.assertRaisesRegex(RuntimeError, "Scene 2"):
                    run_sequence(directory, job, settings)
            self.assertTrue((directory / "scene-01/result.mp4").exists())
            self.assertFalse((directory / "result.mp4").exists())
            self.assertFalse((directory / "result.json").exists())

    async def test_one_request_becomes_one_planned_film_with_optional_controls(self):
        route = Route(
            question="Film",
            task="media",
            format="media",
            media=[{"kind": "video", "prompt": "A boat", "seconds": 3, "use_image": True}],
        )
        prepared = dict(
            prompt="The boat in the reference image sails gently.",
            seconds=3,
            aspect="landscape",
            preserve_appearance=True,
            sequence=True,
            scene_count=0,
            transition="fade",
            continuity="scenes",
            speech_text="",
            speech_language="Auto",
            speech_voice="Ryan",
            speech_style="",
            music_prompt="Quiet piano",
            music_lyrics="",
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.side_effect = [
                (json.dumps(prepared), {}),
                (
                    json.dumps(
                        {"scenes": ["The boat moves gently left.", "The boat moves gently right."]}
                    ),
                    {},
                ),
            ]
            result = await prepare(
                None,
                route,
                [
                    {
                        "role": "user",
                        "content": "Erzeuge einen 12-sekündigen Film im Querformat mit weichen Übergängen und Klaviermusik.",
                    }
                ],
            )
            self.assertEqual(llm.await_count, 2)
            self.assertEqual(len(result.media), 1)
            spec = result.media[0]
            self.assertEqual(
                (spec.seconds, spec.scene_count, spec.aspect, spec.transition),
                (12, 2, "landscape", "fade"),
            )
            self.assertEqual(
                selection(result)[0], ["music-generation", "video-composition", "video-generation"]
            )
            self.assertTrue(spec.use_image)

    async def test_incomplete_storyboard_gets_one_automatic_retry(self):
        route = Route(
            question="Film",
            task="media",
            format="media",
            media=[{"kind": "video", "prompt": "A boat", "seconds": 12}],
        )
        answer = dict(
            prompt="A boat sails.",
            seconds=12,
            preserve_appearance=False,
            speech_text="",
            speech_language="Auto",
            speech_voice="Ryan",
            speech_style="",
            music_prompt="",
            music_lyrics="",
        )
        for repair in (
            json.dumps({"scenes": ["A boat moves left.", "A boat moves right."]}),
            '{"scenes": ["unfinished',
        ):
            with (
                config.bind(config.load_bundle(ROOT / "assistant")),
                patch("orchestrator.llm", new_callable=AsyncMock) as llm,
            ):
                llm.side_effect = [
                    (json.dumps(answer), {}),
                    ('{"scenes": ["unfinished', {}),
                    (repair, {}),
                ]
                result = await prepare(None, route, [])
                self.assertEqual(llm.await_count, 3)
                self.assertEqual(result.media[0].seconds, 12)
                self.assertEqual(len(result.media[0].scenes), 2 if repair.endswith("}") else 0)

    async def test_video_controls_do_not_leak_into_standalone_music(self):
        route = Route(
            question="Music",
            task="media",
            format="media",
            media=[{"kind": "music", "prompt": "Quiet piano", "seconds": 30}],
        )
        answer = dict(
            prompt="Quiet piano",
            seconds=30,
            preserve_appearance=False,
            sequence=True,
            scene_count=3,
            speech_text="",
            speech_language="Auto",
            speech_voice="Ryan",
            speech_style="",
            music_prompt="Quiet piano",
            music_lyrics="",
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.return_value = (json.dumps(answer), {})
            result = await prepare(None, route, [])
            self.assertEqual(llm.await_count, 1)
            self.assertFalse(result.media[0].sequence)
            self.assertEqual(result.media[0].scene_count, 0)

    async def test_disabled_composition_never_plans_scenes(self):
        route = Route(
            question="Film",
            task="media",
            format="media",
            media=[{"kind": "video", "prompt": "A boat", "seconds": 30}],
        )
        answer = dict(
            prompt="A boat sails.",
            seconds=30,
            preserve_appearance=False,
            speech_text="",
            speech_language="Auto",
            speech_voice="Ryan",
            speech_style="",
            music_prompt="",
            music_lyrics="",
        )
        with (
            config.bind(config.load_bundle(ROOT / "assistant")),
            config.select(["video-generation"], []),
            patch("orchestrator.llm", new_callable=AsyncMock) as llm,
        ):
            llm.return_value = (json.dumps(answer), {})
            result = await prepare(None, route, [])
            self.assertEqual(llm.await_count, 1)
            self.assertEqual(result.media[0].seconds, 30)
            self.assertEqual(result.media[0].scenes, [])
            self.assertNotIn("video-composition", selection(result)[0])


if __name__ == "__main__":
    unittest.main()
