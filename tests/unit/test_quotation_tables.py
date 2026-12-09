"""Inventory completeness and units use synthetic spreadsheet cell records."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
from quotation_tables import inventory


def sheet(name, rows):
    return 'Worksheet: "' + name + '"\n' + "\n".join(json.dumps(r) for r in rows)


class Tables(unittest.TestCase):
    def test_inventory_optional_rows_and_per_volume_iops_survive_price_columns(self):
        source = (
            sheet(
                "Sizing",
                [
                    {
                        "A1": "Server",
                        "B1": "vCPU",
                        "C1": "RAM (GB)",
                        "D1": "OS",
                        "E1": "vCPU LP EUR/month",
                    },
                    {"A2": "primary", "B2": 3, "C2": 18, "D2": "Win"},
                    {"A3": "Optional servers"},
                    {"A4": "spare", "B4": 2, "C4": 8, "D4": "Linux"},
                    {"A5": "Total required", "B5": {"cached_value": 3}, "C5": {"cached_value": 18}},
                ],
            )
            + "\n"
            + sheet(
                "Reconciliation",
                [
                    {
                        "A1": "Server",
                        "B1": "vCPU source",
                        "C1": "vCPU previous",
                        "D1": "RAM source",
                        "E1": "RAM previous",
                    },
                    {"A2": "primary", "B2": 3, "C2": 9, "D2": 18, "E2": 90},
                ],
            )
            + "\n"
            + sheet(
                "Volumes",
                [
                    {
                        "A1": "Server",
                        "B1": "Size (GB)",
                        "C1": "IOPS required",
                        "D1": "Achieved IOPS",
                    },
                    {"A2": "primary", "B2": 80, "C2": 700, "D2": 8000},
                    {"A3": "primary", "B3": 160, "C3": 2500, "D3": 16000},
                    {"A4": "spare", "B4": 40, "C4": 300, "D4": 4000},
                ],
            )
        )
        rows = inventory([source])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["vcpus"], 3)
        self.assertFalse(rows[0]["optional"])
        self.assertTrue(rows[1]["optional"])
        self.assertEqual([d["iops"] for d in rows[0]["disks"]], [700, 2500])
        self.assertEqual(rows[0]["os"], "windows")
        self.assertEqual(rows[1]["os"], "linux")

    def test_ambiguous_non_tabular_source_requires_model_interpretation(self):
        self.assertIsNone(inventory(["A narrative with no typed table"]))


if __name__ == "__main__":
    unittest.main()
