"""Synthetic pricing fixtures; no customer workbook or production rates."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
from quotation import Requirements, calculate, render, extraction_schema, source_baselines


def sku(id, product, value, attrs, unit="Hours", **kw):
    return dict(
        id=id,
        productName=product,
        name=kw.pop("name", id),
        region="eu01",
        deprecated="No",
        cpuOverprovisioning=True,
        unit=unit,
        productSpecificAttributes=attrs,
        prices=[dict(currencyCode="EUR", value=str(value))],
        **kw,
    )


class Quotes(unittest.TestCase):
    def test_decoding_requires_explicit_sizing_and_price_basis(self):
        schema = extraction_schema()
        self.assertIn("source_monthly_required", schema["required"])
        self.assertIn("hours", schema["required"])
        self.assertIn("iops", schema["$defs"]["Disk"]["required"])
        self.assertIn("optional", schema["$defs"]["Server"]["required"])

    def test_source_comparison_cannot_use_annual_column_or_conflicting_totals(self):
        from quotation import source_baselines

        sheet = "\n".join(
            [
                '{"A1":"Server","C1":"List price EUR/month","D1":"List price EUR/year"}',
                '{"A2":"Total required","C2":{"cached_value":25},"D2":{"cached_value":300}}',
                '{"A3":"Total optional","C3":4,"D3":48}',
            ]
        )
        self.assertEqual(source_baselines([sheet]), {"required": 25, "optional": 4})
        conflicting = sheet.replace('"cached_value":25', '"cached_value":26')
        self.assertIsNone(source_baselines([sheet, conflicting])["required"])
        self.assertIsNone(source_baselines([sheet.replace("/month", "/year")])["required"])

    def test_ip_quantity_is_not_the_monthly_cost(self):
        from quotation import source_ip_count

        source = "\n".join(
            [
                '{"A1":"Number of IPv4","B1":2}',
                '{"A2":"Public IPv4 price/month","B2":7}',
                '{"A3":"Public IPv4 total, count from parameter","C3":{"cached_value":14}}',
            ]
        )
        self.assertEqual(source_ip_count([source]), 2)

    def setUp(self):
        self.rows = [
            sku("small", "Server", ".1", dict(vCPU=4, ram=32, flavor="small")),
            sku("fit", "Server", ".25", dict(vCPU=8, ram=64, flavor="fit")),
            sku("lowram", "Server", ".2", dict(vCPU=8, ram=16, flavor="lowram")),
            sku(
                "cap",
                "Block Storage",
                ".001",
                dict(storage="volume", type="capacity"),
                "Gigabyte Hours",
            ),
            sku(
                "p1",
                "Block Storage",
                ".01",
                dict(storage="volume", type="performance", maxIOPerSec=1000),
            ),
            sku(
                "p2",
                "Block Storage",
                ".04",
                dict(storage="volume", type="performance", maxIOPerSec=5000),
            ),
            sku("win", "Windows Server", ".02", {}, name="License shared vCPU"),
            sku("ip", "Public IP Address", ".003", {}, name="IPv4"),
        ]
        self.req = Requirements.model_validate(
            dict(
                servers=[
                    dict(
                        name="database",
                        vcpus=6,
                        ram_gib=48,
                        os="windows",
                        evidence="Sizing row 3",
                        disks=[
                            dict(size_gb=120, iops=1000, evidence="D3"),
                            dict(size_gb=240, iops=5000, evidence="D4"),
                        ],
                    )
                ],
                public_ips=2,
            )
        )

    def test_round_up_and_both_disk_costs_and_selected_cpu_license(self):
        r = calculate(self.req, self.rows)
        self.assertEqual(r["mappings"][0]["selected"], [8, 64])
        self.assertEqual(Decimal(r["totals"]["required"]), Decimal("594.72"))
        self.assertEqual(len([x for x in r["lines"] if x["kind"] == "performance"]), 2)
        self.assertEqual(next(x for x in r["lines"] if x["kind"] == "windows")["units"], "8")
        self.assertIn("fit", render(self.req, r))

    def test_optional_quantity_hours(self):
        self.req.servers[0].optional = True
        self.req.servers[0].quantity = 2
        self.req.public_ips = 0
        self.req.hours = 100
        r = calculate(self.req, self.rows)
        self.assertEqual(Decimal(r["totals"]["required"]), 0)
        self.assertEqual(Decimal(r["totals"]["optional"]), Decimal("164"))

    def test_fail_closed_missing_price_performance_and_region(self):
        self.req.servers[0].disks[0].iops = 99999
        self.rows[1]["prices"] = []
        r = calculate(self.req, self.rows)
        self.assertFalse(r["mappings"])
        self.assertTrue(any("compute" in x for x in r["missing"]))
        self.assertTrue(any("performance" in x for x in r["missing"]))
        self.req.region = "eu02"
        self.assertEqual(calculate(self.req, self.rows)["lines"], [])

    def test_reject_deprecated_metro_wrong_billing_and_future(self):
        self.rows[1]["deprecated"] = "Yes"
        self.assertFalse(calculate(self.req, self.rows)["mappings"])
        self.rows[1]["deprecated"] = "No"
        self.rows[1]["productSpecificAttributes"]["metro"] = True
        self.assertFalse(calculate(self.req, self.rows)["mappings"])
        self.rows[1]["productSpecificAttributes"]["metro"] = False
        self.rows[1]["validStart"] = "2999-01-01T00:00:00Z"
        self.assertFalse(calculate(self.req, self.rows)["mappings"])
        self.rows[3]["unit"] = "GB/month"
        self.assertTrue(
            any("unsupported unit" in x for x in calculate(self.req, self.rows)["missing"])
        )


if __name__ == "__main__":
    unittest.main()
