import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/semantic"))
from index_passages import IndexConfig, passages


class Tests(unittest.TestCase):
    def test_text_after_first_four_thousand_is_indexed(self):
        text = "x" * 9200 + " DNS_EXTENSION_DOCUMENTATION " + "y" * 5000
        chunks = list(passages("SKE", text, IndexConfig()))
        self.assertTrue(any("DNS_EXTENSION_DOCUMENTATION" in body for _, body in chunks))

    def test_offsets_and_title_are_preserved(self):
        body = "0123456789" * 1500
        for offset, chunk in passages("Title", body, IndexConfig()):
            self.assertEqual(chunk, "Title\n" + body[offset : offset + 1000])

    def test_document_cap_is_enforced_even_at_last_chunk(self):
        chunks = list(passages("Title", "a" * 64000 + "HIDDEN_TAIL", IndexConfig()))
        self.assertFalse(any("HIDDEN_TAIL" in chunk for _, chunk in chunks))

    def test_overlap_must_be_smaller_than_window(self):
        with self.assertRaises(ValueError):
            IndexConfig(passage_chars=500, overlap_chars=500)

    def test_early_cache_content_is_unchanged(self):
        body = "a" * 4000
        old = [(i, "Title\n" + body[i : i + 1000]) for i in range(0, 4000, 800)]
        self.assertEqual(list(passages("Title", body, IndexConfig(max_document_chars=4000))), old)


if __name__ == "__main__":
    unittest.main(verbosity=2)
