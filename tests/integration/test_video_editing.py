"""CPU FFmpeg acceptance: exact cuts/fades, mixed source fps and output decoding."""

import json
import subprocess
import tempfile
import sys
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from pathlib import Path
from video_sequence import assemble, plan_frames


def probe(path):
    return json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames,width,height,r_frame_rate:format=duration",
                "-of",
                "json",
                str(path),
            ]
        )
    )


class EditingTests(unittest.TestCase):
    def test_continuation_extracts_valid_frames_across_source_frame_rates(self):
        import video_sequence

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            renderer = d / "synthetic_worker.py"
            renderer.write_text("""
import json,sys,subprocess
from pathlib import Path
p=Path(sys.argv[1]);job=json.loads((p/'request.json').read_text())
fps=16 if job['input_count'] else 24
if job['input_count']: assert (p/'input-0.png').is_file()
subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',f"color=c=red:s=160x96:r={fps}:d={job['seconds']}",'-c:v','libx264','-threads','2','-pix_fmt','yuv420p',str(p/'result.mp4')],check=True)
(p/'result.json').write_text(json.dumps(dict(width=160,height=96,fps=fps,model='synthetic',revision='test')))
""")
            job = dict(
                kind="video",
                seconds=12,
                scenes=["First part", "Second part", "Third part"],
                transition="cut",
                continuity="continue",
                seed=42,
                input_count=0,
            )
            config = {
                "video_sequence": {"fade_seconds": 0.5},
                "video": {"fps": 24, "max_seconds": 10},
            }

            def child(command, **kwargs):
                return subprocess.Popen([sys.executable, str(renderer), command[-1]], **kwargs)

            with patch.object(
                video_sequence, "subprocess", SimpleNamespace(Popen=child, run=subprocess.run)
            ):
                result = video_sequence.run_sequence(d, job, config)
            self.assertEqual(result["frames"], 288)
            self.assertTrue((d / "scene-02/input-0.png").is_file())
            self.assertTrue((d / "scene-03/input-0.png").is_file())
            self.assertEqual(int(probe(d / "silent.mp4")["streams"][0]["nb_read_frames"]), 288)

    def test_cut_and_fade_preserve_total_time_with_different_source_rates(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            paths = [d / "red.mp4", d / "blue.mp4"]
            for path, color, fps in zip(paths, ("red", "blue"), (16, 24), strict=True):
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c={color}:s=160x96:r={fps}:d=7",
                        "-c:v",
                        "libx264",
                        "-threads",
                        "2",
                        "-pix_fmt",
                        "yuv420p",
                        str(path),
                    ],
                    check=True,
                )
            for transition in ("cut", "fade"):
                frames, overlap = plan_frames(12, 2, 24, 10, transition, 0.5)
                target = d / (transition + ".mp4")
                assemble(paths, target, frames, overlap, 24, 160, 96)
                result = probe(target)
                self.assertEqual(int(result["streams"][0]["nb_read_frames"]), 288)
                self.assertAlmostEqual(float(result["format"]["duration"]), 12, places=2)
                # A cut changes directly from red to blue. A dissolve blends both
                # channels halfway through the overlap, proving it was applied.
                pixel = subprocess.check_output(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-ss",
                        "6",
                        "-i",
                        str(target),
                        "-vf",
                        "scale=1:1",
                        "-frames:v",
                        "1",
                        "-f",
                        "rawvideo",
                        "-pix_fmt",
                        "rgb24",
                        "-",
                    ]
                )
                if transition == "fade":
                    self.assertGreater(pixel[0], 60)
                    self.assertGreater(pixel[2], 60)
                else:
                    self.assertGreater(pixel[2], 200)
                    self.assertLess(pixel[0], 30)


if __name__ == "__main__":
    unittest.main()
