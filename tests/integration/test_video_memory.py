"""Run in the media image: compare chunked and unchunked Wan-style MLPs on CPU."""

import unittest
from types import SimpleNamespace
import torch
from diffusers.models.attention import FeedForward
from quantized_video import chunk_feed_forward


class VideoMemoryTests(unittest.TestCase):
    def test_chunking_preserves_each_block_and_partial_final_chunk(self):
        torch.manual_seed(42)
        blocks = [
            SimpleNamespace(
                ffn=FeedForward(64, inner_dim=128, activation_fn="gelu-approximate").eval()
            )
            for _ in range(2)
        ]
        inputs = [torch.randn(2, n, 64) for n in (7, 1025)]
        with torch.inference_mode():
            expected = [[block.ffn(x) for x in inputs] for block in blocks]
            chunk_feed_forward(SimpleNamespace(blocks=blocks), chunk_size=128)
            for block, references in zip(blocks, expected):
                for x, reference in zip(inputs, references):
                    torch.testing.assert_close(block.ffn(x), reference, rtol=1e-5, atol=1e-5)


if __name__ == "__main__":
    unittest.main()
