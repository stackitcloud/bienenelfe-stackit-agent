import sys, unittest, copy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evaluation"))
import evidence
import yaml

ROOT = Path(__file__).resolve().parents[2] / "evaluation"


class Tests(unittest.TestCase):
    def setUp(self):
        self.group = {
            "id": "dns",
            "reference_url": "https://github.com/stackitcloud/repo/blob/abc/docs/dns.md",
            "passage_anchors": ["dns", "enabled"],
        }
        self.case = {"groups": [self.group]}

    def test_matching_repo_is_not_document_evidence(self):
        c = evidence.coverage(
            self.case,
            [
                {
                    "url": "https://github.com/stackitcloud/repo/blob/def/README.md",
                    "text": "dns enabled",
                }
            ],
        )
        self.assertEqual(c["document_coverage"], 0)

    def test_matching_document_without_passage_does_not_pass(self):
        c = evidence.coverage(
            self.case, [{"url": self.group["reference_url"], "text": "Introduction only"}]
        )
        self.assertEqual(c["document_coverage"], 1)
        self.assertEqual(c["passage_anchor_coverage"], 0)

    def test_unrelated_passages_are_not_combined(self):
        c = evidence.coverage(
            self.case,
            [
                {"url": self.group["reference_url"], "text": "dns"},
                {"url": self.group["reference_url"], "text": "enabled"},
            ],
        )
        self.assertEqual(c["passage_anchor_coverage"], 0)

    def test_commit_change_is_recognized_as_same_document(self):
        c = evidence.coverage(
            self.case,
            [
                {
                    "url": self.group["reference_url"].replace("/abc/", "/def/"),
                    "text": "DNS is ENABLED",
                }
            ],
        )
        self.assertEqual(c["passage_anchor_coverage"], 1)
        self.assertIsNone(c["answer_factual_accuracy"])

    def test_snapshots_and_all_anchors_verified(self):
        spec = yaml.safe_load((ROOT / "evidence-cases.yaml").read_text())
        snap = yaml.safe_load((ROOT / "evidence-snapshot.yaml").read_text())
        evidence.validate_references(spec, snap)
        self.assertEqual(len(spec["cases"]), 12)

    def test_reference_tampering_rejected(self):
        spec = yaml.safe_load((ROOT / "evidence-cases.yaml").read_text())
        snap = yaml.safe_load((ROOT / "evidence-snapshot.yaml").read_text())
        snap["documents"][0]["text"] = "tampered"
        with self.assertRaises(ValueError):
            evidence.validate_references(spec, snap)


if __name__ == "__main__":
    unittest.main(verbosity=2)
