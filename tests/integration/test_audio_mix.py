"""Run in the media image; validate real FFmpeg output without model weights."""

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from audio_mix import duration, mix

SETTINGS = dict(music_gain_with_speech=0.18, music_gain=0.8, fade_seconds=0.3)


def tone(path, seconds, frequency):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration={seconds}",
            str(path),
        ],
        check=True,
    )


def video_hash(path):
    return hashlib.sha256(
        subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-c:v",
                "copy",
                "-f",
                "h264",
                "-",
            ]
        )
    ).hexdigest()


class MixTests(unittest.TestCase):
    def test_soundtrack_duration_and_unchanged_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=64x64:r=16:d=3",
                    "-c:v",
                    "libx264",
                    str(d / "silent.mp4"),
                ],
                check=True,
            )
            tone(d / "speech.wav", 1, 400)
            tone(d / "music.wav", 10, 800)
            mix(d, 3, SETTINGS, video=True)
            self.assertAlmostEqual(duration(d / "result.mp4"), 3, places=2)
            self.assertEqual(video_hash(d / "silent.mp4"), video_hash(d / "result.mp4"))
            mix(d, 3, SETTINGS)
            self.assertAlmostEqual(duration(d / "result.wav"), 3, places=2)

    def test_speech_only_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            tone(d / "speech.wav", 8, 400)
            mix(d, 8, SETTINGS)
            self.assertAlmostEqual(duration(d / "result.wav"), 8, places=4)

    def test_long_speech_is_rejected_without_cutting_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            tone(d / "speech.wav", 5, 400)
            with self.assertRaisesRegex(ValueError, "no words were cut"):
                mix(d, 3, SETTINGS)
            self.assertFalse((d / "result.wav").exists())


if __name__ == "__main__":
    unittest.main()
