"""Raster models receive visual prose, never the serialized graph editing contract."""

from contextlib import nullcontext
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/media"))
import flux3


class HandoffTests(unittest.TestCase):
    def test_plans_do_not_replace_or_append_to_the_visual_caption(self):
        for representation in (None, "diagram", "illustration"):
            for reference in (False, True):
                with self.subTest(representation=representation, reference=reference):
                    calls = []
                    caption = "A carefully laid out blue and white architecture drawing."
                    result = SimpleNamespace(width=128, height=96)

                    class Pipeline:
                        def __init__(self, kind):
                            self.kind = kind

                        def load_components(self, **kw):
                            calls.append((self.kind, "load"))

                        def to(self, device):
                            return self

                        def __call__(self, **kw):
                            calls.append((self.kind, kw))
                            return caption if self.kind == "prompt" else [result]

                    prompt = Pipeline("prompt")
                    image = Pipeline("image")
                    blocks = SimpleNamespace(
                        sub_blocks={
                            "prompt_upsampler": SimpleNamespace(init_pipeline=lambda _: prompt)
                        },
                        init_pipeline=lambda _: image,
                    )
                    modules = {
                        "torch": SimpleNamespace(
                            bfloat16="bf16",
                            float32="fp32",
                            inference_mode=nullcontext,
                            cuda=SimpleNamespace(
                                empty_cache=lambda: calls.append(("release", "prompt"))
                            ),
                            Generator=lambda **_: SimpleNamespace(manual_seed=lambda seed: seed),
                        ),
                        "diffusers": SimpleNamespace(
                            ModularPipeline=SimpleNamespace(
                                from_pretrained=lambda *a, **k: SimpleNamespace(blocks=blocks)
                            )
                        ),
                    }
                    dependency = {
                        "role": "prompt_upsampler",
                        "directory": "prompt",
                        "model": "model",
                        "revision": "pinned",
                    }
                    spec = {
                        "dependencies": [dependency],
                        "steps": 16,
                        "sizes": {"landscape": [128, 96]},
                    }
                    job = {
                        "prompt": "Draw an application architecture.",
                        "seed": 42,
                        "aspect": "landscape",
                    }
                    if representation:
                        job["image_plan"] = {
                            "representation": representation,
                            "description": "INTERNAL_PLAN_ONLY",
                            "nodes": [{"id": "internal_component", "action": "ADD"}],
                        }
                    images = [SimpleNamespace(size=(128, 96))] if reference else []
                    with (
                        patch.dict(sys.modules, modules),
                        patch.object(
                            Path,
                            "read_text",
                            return_value=json.dumps({"model": "model", "revision": "pinned"}),
                        ),
                    ):
                        _, meta = flux3.generate_image(
                            Path("/model"), spec, job, images, lambda *a: None
                        )
                    prompt_call = next(v for k, v in calls if k == "prompt" and isinstance(v, dict))
                    image_call = next(v for k, v in calls if k == "image" and isinstance(v, dict))
                    self.assertEqual(prompt_call["prompt"], job["prompt"])
                    self.assertEqual(image_call["prompt"], caption)
                    self.assertEqual(meta["prepared_prompt"], caption)
                    self.assertEqual(meta["prompt_source"], "request")
                    self.assertEqual(meta["prompt_upsampler"]["model"], "model")
                    self.assertEqual(prompt_call.get("image", []), images)
                    self.assertEqual(image_call.get("image", []), images)
                    self.assertLess(
                        calls.index(("release", "prompt")), calls.index(("image", "load"))
                    )


if __name__ == "__main__":
    unittest.main()
