import sys, unittest, threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/semantic"))
from fastapi import HTTPException
from reranker import Reranker, Request


class FakeModel:
    def predict(self, pairs, **kwargs):
        return list(range(len(pairs)))


class Tests(unittest.TestCase):
    def ready(self):
        r = Reranker()
        r.model = FakeModel()
        r.cfg = SimpleNamespace(batch_size=8)
        r.state = {"status": "ready", "model": "model", "revision": "a" * 40}
        return r

    def test_unready_is_explicit(self):
        with self.assertRaises(HTTPException) as e:
            Reranker().predict(Request(query="q", texts=["text"]))
        self.assertEqual(e.exception.status_code, 503)

    def test_busy_does_not_queue(self):
        r = self.ready()
        r.lock.acquire()
        with self.assertRaises(HTTPException) as e:
            r.predict(Request(query="q", texts=["text"]))
        self.assertEqual(e.exception.status_code, 429)
        r.lock.release()

    def test_input_size_is_bounded(self):
        with self.assertRaises(ValueError):
            Request(query="q", texts=["a"] * 41)
        with self.assertRaises(HTTPException) as e:
            self.ready().predict(Request(query="q", texts=["a" * 6001]))
        self.assertEqual(e.exception.status_code, 422)

    def test_scores_match_original_input_indices(self):
        r = self.ready()
        result = r.predict(Request(query="q", texts=["one", "two"]))
        self.assertEqual(result["scores"], [{"index": 0, "score": 0.0}, {"index": 1, "score": 1.0}])
        self.assertFalse(r.lock.locked())

    def test_exception_releases_capacity(self):
        class Broken:
            def predict(self, *a, **kw):
                raise RuntimeError("test failure")

        r = self.ready()
        r.model = Broken()
        with self.assertRaises(RuntimeError):
            r.predict(Request(query="q", texts=["one"]))
        self.assertFalse(r.lock.locked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
