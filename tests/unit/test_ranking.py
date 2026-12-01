import sys, unittest, copy, json
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
import httpx, ranking
from runtime_config import Reranking


class Tests(unittest.TestCase):
    def setUp(self):
        self.items = [
            {"id": str(i), "url": "https://example.org/" + str(i), "text": "Text " + str(i)}
            for i in range(10)
        ]
        self.settings = Reranking(enabled=True, candidates=8)

    def response(self, scores):
        return httpx.Response(
            200,
            request=httpx.Request("POST", "http://semantic:8091/rerank"),
            content=json.dumps({"scores": scores, "model": "fixed-model", "revision": "a" * 40}),
        )

    def test_disabled_does_not_call_model(self):
        with patch.object(ranking.httpx, "post", side_effect=AssertionError()):
            result, audit = ranking.rank("q", self.items, self.settings, "key", False)
        self.assertEqual(result, self.items)
        self.assertEqual(audit["status"], "disabled")

    def test_reordering_preserves_all_documents_and_text(self):
        original = copy.deepcopy(self.items)
        with patch.object(
            ranking.httpx,
            "post",
            return_value=self.response([{"index": i, "score": i} for i in range(8)]),
        ):
            result, audit = ranking.rank("q", self.items, self.settings, "key")
        self.assertEqual(
            [x["id"] for x in result], ["7", "6", "5", "4", "3", "2", "1", "0", "8", "9"]
        )
        self.assertEqual(self.items, original)
        self.assertEqual(audit["status"], "applied")
        self.assertEqual(
            {x["id"]: x["text"] for x in result}, {x["id"]: x["text"] for x in original}
        )

    def test_timeout_uses_original_order(self):
        with patch.object(ranking.httpx, "post", side_effect=httpx.ReadTimeout("timed out")):
            result, audit = ranking.rank("q", self.items, self.settings, "key")
        self.assertEqual(result, self.items)
        self.assertEqual(audit["status"], "fallback")

    def test_incomplete_or_invalid_scores_fall_back(self):
        for scores in (
            [{"index": 0, "score": 1}],
            [{"index": i, "score": float("nan")} for i in range(8)],
            [{"index": 0, "score": 1} for i in range(8)],
        ):
            with patch.object(ranking.httpx, "post", return_value=self.response(scores)):
                result, audit = ranking.rank("q", self.items, self.settings, "key")
            self.assertEqual(result, self.items)
            self.assertEqual(audit["status"], "fallback")

    def test_excerpt_budget_applies_to_every_pair(self):
        items = [{**x, "text": "z" * 10000} for x in self.items]
        with patch.object(
            ranking.httpx,
            "post",
            return_value=self.response([{"index": i, "score": i} for i in range(8)]),
        ) as post:
            ranking.rank("q" * 3000, items, self.settings, "key")
        body = post.call_args.kwargs["json"]
        self.assertEqual(len(body["texts"]), 8)
        self.assertTrue(all(len(x) <= self.settings.excerpt_chars for x in body["texts"]))
        self.assertEqual(len(body["query"]), 2000)

    def test_candidate_hash_independent_of_result_scores(self):
        self.assertEqual(
            ranking.candidate_hash(self.items),
            ranking.candidate_hash([{**x, "rerank_score": 100} for x in self.items]),
        )
        self.assertNotEqual(
            ranking.candidate_hash(self.items),
            ranking.candidate_hash([{**x, "text": "different"} for x in self.items]),
        )

    def test_bounds_rejected(self):
        for kwargs in ({"candidates": 1000}, {"timeout_seconds": 0}, {"excerpt_chars": 100000}):
            with self.assertRaises(ValueError):
                Reranking(**kwargs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
