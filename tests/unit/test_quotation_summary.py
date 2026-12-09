"""Summaries preserve prior quote arithmetic and obey requested presentation language."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
from quotation_summary import previous_quote, render_summary, source_categories

REPORT = """**STACKIT cost comparison (catalogue estimate, non-binding)**
Region: eu01; 100 h/month; EUR, net.
| vm | compute | [ST-000001](https://pim.api.stackit.cloud/v2/skus/ST-000001?language=en) | 2 × 0.125 | 25.00 | False |
| vm | capacity | [ST-000002](https://pim.api.stackit.cloud/v2/skus/ST-000002?language=en) | 20 × 0.001 | 2.00 | False |
| vm | performance | [ST-000003](https://pim.api.stackit.cloud/v2/skus/ST-000003?language=en) | 1 × 0.01 | 1.00 | False |
| vm | windows | [ST-000004](https://pim.api.stackit.cloud/v2/skus/ST-000004?language=en) | 4 × 0.02 | 8.00 | False |
| spare | compute | [ST-000001](https://pim.api.stackit.cloud/v2/skus/ST-000001?language=en) | 1 × 0.125 | 12.50 | True |
**Priced required infrastructure: 36.00 EUR/month; 432.00 EUR/year.**
Optional: 12.50 EUR/month; 150.00 EUR/year.
"""


class Summary(unittest.TestCase):
    def test_summary_uses_exact_existing_arithmetic_and_no_detail_rows(self):
        quote = previous_quote([{"role": "assistant", "content": REPORT}])
        self.assertEqual(quote["totals"]["storage", False], Decimal(3))
        self.assertEqual(quote["totals"]["servers", True], Decimal("12.5"))
        result = render_summary(quote, None, "de")
        self.assertIn("Kostenvergleich nach Kategorien", result)
        self.assertIn("Lizenzen", result)
        self.assertIn("36.00*", result)
        self.assertNotIn("pim.api", result)
        self.assertNotIn("cost comparison", result)
        self.assertNotIn("Monthly", result)
        self.assertLess(len(result), 2000)
        self.assertIn("Cost comparison by category", render_summary(quote, None, "en"))

    def test_truncated_quote_cannot_be_summarized_as_a_lower_total(self):
        missing_line = "\n".join(
            line for line in REPORT.splitlines() if "| performance |" not in line
        )
        self.assertIsNone(previous_quote([{"role": "assistant", "content": missing_line}]))
        self.assertIsNone(
            previous_quote([{"role": "assistant", "content": REPORT.split("**Priced")[0]}])
        )

    def test_summary_does_not_run_extraction_or_price_lookup(self):
        import asyncio
        from unittest.mock import patch
        from quotation import run

        with patch("orchestrator.llm", side_effect=AssertionError("No new extraction")):
            result = asyncio.run(
                run(
                    None,
                    None,
                    [
                        {"role": "assistant", "content": REPORT},
                        {"role": "user", "content": "Fasse die Kosten nach Kategorien zusammen."},
                    ],
                    {},
                    "unused",
                    view="summary",
                    language="de",
                )
            )
        self.assertIn("Kostenvergleich nach Kategorien", result)

    def test_invalid_prior_amounts_are_not_used(self):
        self.assertIsNone(
            previous_quote([{"role": "assistant", "content": REPORT.replace("0.125", "NaN")}])
        )
        self.assertIsNone(previous_quote([{"role": "user", "content": REPORT}]))

    def test_source_category_totals_and_reconciliation(self):
        import json

        rows = [
            {
                "A1": "Server",
                "B1": "vCPU",
                "C1": "RAM (GB)",
                "D1": "CPU LP EUR/month",
                "E1": "RAM LP EUR/month",
                "F1": "Storage LP EUR/month",
                "G1": "Windows LP EUR/month",
                "H1": "SQL LP EUR/month",
                "I1": "List price EUR/month",
            },
            {"A2": "one", "B2": 2, "C2": 8, "D2": 10, "E2": 5, "F2": 7, "G2": 3, "H2": 9, "I2": 34},
            {"A3": "Public IPv4", "I3": 2},
        ]
        doc = 'Worksheet: "Costs"\n' + "\n".join(json.dumps(r) for r in rows)
        result = source_categories([doc], {"required": 36})
        self.assertEqual(result["servers", False], 15)
        self.assertEqual(result["licenses", False], 12)
        self.assertEqual(result["network", False], 2)
        self.assertIsNone(source_categories([doc], {"required": 99}))


if __name__ == "__main__":
    unittest.main()
