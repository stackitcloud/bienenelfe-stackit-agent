"""Audio/video references stay out of language-model context and are task-local."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
from attachments import text_content, video_reference
from routing import Route, selection
import runtime_config as config

ROOT = Path(__file__).resolve().parents[2]


class AudioReferences(unittest.TestCase):
    def test_context_redaction_and_latest_video(self):
        url = "https://example.com/media/jobs/" + "a" * 32 + "/result.mp4?expires=123&key=secret"
        messages = [
            {"role": "assistant", "content": "<video>\n" + url.replace("&", "&amp;") + "\n</video>"}
        ]
        self.assertEqual(video_reference(messages), url)
        self.assertNotIn("secret", text_content(messages[0]))
        self.assertIn("Generated video", text_content(messages[0]))
        self.assertEqual(video_reference([{"role": "user", "content": url}]), "")
        audio = {"role": "assistant", "content": url.replace(".mp4", ".wav")}
        self.assertNotIn("secret", text_content(audio))
        self.assertEqual(video_reference([audio]), "")

    def test_composite_selects_all_needed_capabilities(self):
        route = Route(
            question="Create",
            task="media",
            format="media",
            media=[
                {
                    "kind": "video",
                    "prompt": "Bird flying",
                    "speech_text": "A bird flies.",
                    "music_prompt": "Quiet piano",
                }
            ],
        )
        with config.bind(config.load_bundle(ROOT / "assistant")):
            plugins, sources, rejected = selection(route)
        self.assertEqual(
            set(plugins), {"video-generation", "speech-generation", "music-generation"}
        )
        self.assertFalse(sources or rejected)


if __name__ == "__main__":
    unittest.main()
