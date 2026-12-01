"""Protect split boundaries, replay evidence and separation of metrics from quality."""

import importlib.util, sys, unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "evaluation"
sys.path.insert(0, str(BASE))
spec = importlib.util.spec_from_file_location("evaluation_run", BASE / "run.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Tests(unittest.TestCase):
    def test_original_catalog_and_two_conversation_regressions(self):
        cases = m.validate(m.load(BASE / "cases.yaml"))
        self.assertEqual(len(cases), 62)
        self.assertEqual(len({c["topic"] for c in cases}), 10)
        self.assertEqual(sum(c["split"] == "holdout" for c in cases), 20)
        self.assertTrue(all(c["review_status"] == "pending" for c in cases))

    def test_duplicate_case_rejected(self):
        c = m.load(BASE / "cases.yaml")
        c["cases"].append(c["cases"][0])
        with self.assertRaises(AssertionError):
            m.validate(c)

    def test_retrieval_diagnostics_do_not_score_answer_quality(self):
        c = m.load(BASE / "cases.yaml")["cases"][0]
        d = m.diagnostics(c, None, [{"url": c["reference_sources"][0]}])
        self.assertIsNone(d["nonempty"])
        self.assertIsNone(d["reference_link_present"])
        self.assertIsNone(d["manual_quality_score"])
        self.assertEqual(d["source_family_coverage"], 1)

    def test_source_family_match_respects_url_boundary(self):
        self.assertTrue(
            m.matches(
                "https://github.com/stackitcloud/stackit-cli/blob/abc/README.md",
                "https://github.com/stackitcloud/stackit-cli",
            )
        )
        self.assertFalse(
            m.matches(
                "https://github.com/stackitcloud/stackit-cli-evil",
                "https://github.com/stackitcloud/stackit-cli",
            )
        )

    def test_plain_reference_link_is_not_factual_proof(self):
        c = m.load(BASE / "cases.yaml")["cases"][0]
        d = m.diagnostics(c, "Everything is true https://invalid.example", [])
        self.assertTrue(d["reference_link_present"])
        self.assertEqual(d["source_family_coverage"], 0)
        self.assertIsNone(d["manual_quality_score"])

    def test_cases_never_contain_assistant_answers(self):
        self.assertTrue(
            all(
                msg["role"] == "user"
                for c in m.load(BASE / "cases.yaml")["cases"]
                for msg in c["messages"]
            )
        )

    def test_frozen_replay_cannot_silently_use_research_backend(self):
        from unittest.mock import patch

        with patch.object(
            sys,
            "argv",
            [
                "run.py",
                "--mode",
                "frozen",
                "--backend",
                "assistant",
                "--check",
                "--output",
                "/tmp/unused",
            ],
        ):
            with self.assertRaises(ValueError):
                m.main()

    def test_explicit_ids_cannot_cross_holdout_boundary(self):
        from unittest.mock import patch

        with patch.object(
            sys,
            "argv",
            [
                "run.py",
                "--ids",
                "pim-05",
                "--split",
                "development",
                "--check",
                "--output",
                "/tmp/unused",
            ],
        ):
            with self.assertRaises(AssertionError):
                m.main()


if __name__ == "__main__":
    unittest.main(verbosity=2)
