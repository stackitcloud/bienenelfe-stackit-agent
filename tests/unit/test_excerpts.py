import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
from passages import excerpt


class Tests(unittest.TestCase):
    def test_relevant_late_passage_is_not_replaced_by_document_head(self):
        body = (
            "# Intro\n"
            + "Unrelated text.\n" * 700
            + "\n## DNS extension\nUse the dns extension with enabled true and zones.\n"
            + "Tail.\n" * 100
        )
        text, meta = excerpt(body, "SKE schema", ["dns", "extension", "enabled", "zones"])
        self.assertIn("enabled true", text)
        self.assertGreater(meta["start_char"], 4000)
        self.assertIn("DNS extension", text)

    def test_semantic_match_supports_cross_language_selection(self):
        body = "prefix\n" * 900 + "Matching English passage with Kubernetes DNS." + "tail" * 100
        text, meta = excerpt(
            body,
            "Title",
            ["deutschefrage"],
            semantic_fragment="Matching English passage with Kubernetes DNS.",
        )
        self.assertIn("Matching English passage", text)
        self.assertGreater(meta["start_char"], 4000)

    def test_exact_character_budget(self):
        text, _ = excerpt("x" * 10000, "Title" * 100, ["x"], limit=1000)
        self.assertLessEqual(len(text), 1000)

    def test_document_budget(self):
        text, _ = excerpt("x" * 64000 + "secret-tail", "Title", ["secret-tail"])
        self.assertNotIn("secret-tail", text)

    def test_missing_terms_produce_bounded_document_start(self):
        text, meta = excerpt("Start\n" + "a" * 10000, "Title", ["unknown"])
        self.assertIn("Start", text)
        self.assertEqual(meta["start_char"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
