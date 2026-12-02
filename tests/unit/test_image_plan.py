"""Image contract integrity and bounded review behavior, without GPU/model calls."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT / "services/contracts"),
    str(ROOT / "services/media"),
    str(ROOT / "services/knowledge"),
]
from image_plan import (
    ImagePlan,
    compile_prompt,
    digest,
    checks,
    assess_review,
    assess_observation,
    envelope,
)
import image_review


def sample():
    return ImagePlan.model_validate(
        {
            "operation": "edit",
            "scope": "patch",
            "representation": "diagram",
            "description": "Move the cache connection from the edge proxy to the application.",
            "nodes": [
                {"id": "proxy", "label": "Edge proxy"},
                {"id": "app", "label": "Application"},
                {"id": "cache", "label": "Cache"},
            ],
            "connections": [{"source": "app", "target": "cache"}],
            "remove_connections": [{"source": "proxy", "target": "cache"}],
        }
    )


class PlanTests(unittest.TestCase):
    def test_graph_validation_rejects_unknown_conflicting_duplicate_and_removed_nodes(self):
        for change in [
            {"connections": [{"source": "missing", "target": "cache"}]},
            {"connections": [{"source": "proxy", "target": "cache"}]},
            {"nodes": [{"id": "proxy", "label": "One"}, {"id": "proxy", "label": "Two"}]},
            {
                "nodes": [
                    {"id": "proxy", "label": "Proxy"},
                    {"id": "app", "label": "App", "action": "remove"},
                    {"id": "cache", "label": "Cache"},
                ]
            },
            {"operation": "create"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                ImagePlan.model_validate({**sample().model_dump(), **change})

    def test_serialization_round_trip_and_compilation_preserve_contract(self):
        plan = sample()
        original = digest(plan)
        reloaded = ImagePlan.model_validate_json(plan.model_dump_json())
        self.assertEqual(original, digest(reloaded))
        prompt = compile_prompt(plan)
        self.assertIn('starting at "Application" and ending at "Cache"', prompt)
        self.assertIn('No connection in either direction between "Edge proxy" and "Cache"', prompt)
        self.assertIn("Preserve all unmentioned", prompt)
        self.assertNotIn('"id":', prompt)
        compile_prompt(plan, ["connection:0"])
        self.assertEqual(original, digest(plan))
        self.assertEqual(envelope(plan)["plan"], plan.model_dump())

    def test_schema_export_matches_contract(self):
        self.assertEqual(
            json.loads((ROOT / "services/contracts/image-plan-v1.schema.json").read_text()),
            ImagePlan.model_json_schema(),
        )

    def test_malformed_partial_duplicate_or_unknown_reviews_are_uncertain(self):
        expected = checks(sample())
        for value in [
            "not json",
            '{"checks":[]}',
            json.dumps({"checks": [{"id": "invented", "verdict": "pass", "observation": "OK"}]}),
        ]:
            self.assertEqual(assess_review(value, expected)["status"], "uncertain")
        complete = [{"id": c["id"], "verdict": "pass", "observation": "visible"} for c in expected]
        self.assertEqual(
            assess_review(json.dumps({"checks": complete}), expected)["status"], "pass"
        )
        self.assertEqual(
            assess_review(json.dumps({"checks": complete + complete[:1]}), expected)["status"],
            "uncertain",
        )

    def test_one_retry_keeps_original_reference_and_plan_and_selects_better_result(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            plan = sample()
            job = {"kind": "image", "image_plan": plan.model_dump(), "seed": 42, "input_count": 1}
            (directory / "plan.json").write_text(json.dumps(envelope(plan)))
            (directory / "input-0.png").write_bytes(b"original-image")
            calls = []

            def runner(command, check):
                folder = Path(command[-1])
                request = json.loads((folder / "request.json").read_text())
                calls.append(request)
                if request["kind"] == "image":
                    self.assertEqual(request["image_plan"], job["image_plan"])
                    self.assertEqual((folder / "input-0.png").read_bytes(), b"original-image")
                    (folder / "result.png").write_bytes(str(request["seed"]).encode())
                    (folder / "result.json").write_text(json.dumps({"seed": request["seed"]}))
                else:
                    self.assertNotIn("Requirements:", request["prompt"])
                    source = "proxy" if folder.parent.name == "attempt-0" else "app"
                    (folder / "answer.txt").write_text(
                        json.dumps(
                            {
                                "nodes": [{"id": n.id, "state": "visible"} for n in plan.nodes],
                                "edges": [{"source": source, "target": "cache"}],
                                "complete": True,
                                "before_edges": [{"source": "proxy", "target": "cache"}],
                                "before_complete": True,
                                "preservation": "pass",
                                "observation": "Other components and layout are unchanged.",
                            }
                        )
                    )

            image_review.run(directory, job, runner)
            self.assertEqual(len(calls), 4)
            result = json.loads((directory / "result.json").read_text())
            self.assertEqual(result["selected_attempt"], 1)
            self.assertEqual(result["review"]["status"], "pass")
            self.assertEqual(result["plan_sha256"], digest(plan))
            self.assertEqual((directory / "result.png").read_bytes(), b"43")

    def test_blind_inventory_is_compared_to_target_in_code(self):
        plan = sample()
        inventory = {
            "nodes": [{"id": n.id, "state": "visible"} for n in plan.nodes],
            "edges": [{"source": "proxy", "target": "cache"}],
            "complete": True,
            "before_edges": [{"source": "proxy", "target": "cache"}],
            "before_complete": True,
            "preservation": "pass",
            "observation": "Other components and layout unchanged.",
        }
        result = assess_observation(json.dumps(inventory), plan)
        verdicts = {c["id"]: c["verdict"] for c in result["checks"]}
        self.assertEqual(verdicts["connection:0"], "fail")
        self.assertEqual(verdicts["remove:0"], "fail")
        inventory.update(edges=[], complete=False)
        result = assess_observation(json.dumps(inventory), plan)
        self.assertEqual(result["status"], "uncertain")
        inventory["nodes"] = []
        self.assertEqual(assess_observation(json.dumps(inventory), plan)["status"], "uncertain")

    def test_tampered_plan_is_rejected_before_render(self):
        with tempfile.TemporaryDirectory() as name:
            p = Path(name)
            (p / "plan.json").write_text(
                json.dumps({"sha256": "changed", "plan": sample().model_dump()})
            )
            with (
                self.assertRaises(ValueError),
                patch.object(image_review.subprocess, "run") as runner,
            ):
                image_review.run(p, {"image_plan": sample().model_dump()}, runner)
            runner.assert_not_called()


if __name__ == "__main__":
    unittest.main()
