"""Run inside knowledge container; validates locally, never plans/applies."""

import httpx

HEADER = """terraform {
 required_providers {
  stackit = { source="stackitcloud/stackit", version="= 0.123.0" }
 }
}
provider "stackit" {}
"""
ZONE = """resource "stackit_dns_zone" "example" {
 project_id="11111111-1111-1111-1111-111111111111"
 name="example"
 dns_name="example.com"
 type="primary"
}
resource "stackit_dns_record_set" "example" {
 project_id="11111111-1111-1111-1111-111111111111"
 zone_id=stackit_dns_zone.example.zone_id
 name="www.example.com"
 type="A"
 records=["192.0.2.1"]
}
"""
cases = [
    ("valid", HEADER, True, []),
    ("valid-dns", HEADER + ZONE, True, []),
    ("composite-id-normalized", HEADER + ZONE.replace(".zone_id", ".id"), True, []),
    (
        "bad-schema",
        HEADER
        + 'resource "stackit_network" "x" { project_id="x"\n name="x"\n invented_field=true\n}\n',
        False,
        [],
    ),
    ("external-provider", HEADER + 'provider "external" {}\n', False, []),
    ("remote-module", HEADER + 'module "x" { source="https://example.com/x.zip" }\n', False, []),
    ("backend", HEADER + 'terraform { backend "http" {} }\n', False, []),
]
beta = (
    'data "stackit_machine_types" "example" { project_id="11111111-1111-1111-1111-111111111111" }\n'
)
cases.append(
    (
        "beta-explicit-false",
        HEADER.replace(
            'provider "stackit" {}', 'provider "stackit" { enable_beta_resources=false }'
        )
        + beta,
        False,
        ["stackit_machine_types"],
    )
)
cases.extend(
    [
        ("beta-missing-normalized", HEADER + beta, True, ["stackit_machine_types"]),
        (
            "beta-enabled",
            HEADER.replace(
                'provider "stackit" {}', 'provider "stackit" { enable_beta_resources=true }'
            )
            + beta,
            True,
            ["stackit_machine_types"],
        ),
    ]
)
with httpx.Client(timeout=30) as c:
    for name, code, expected, types in cases:
        response = c.post(
            "http://validator:8092/validate", json={"code": code, "beta_types": types}
        )
        response.raise_for_status()
        d = response.json()
        assert d["valid"] == expected, (name, d)
        print(name, "PASS", flush=True)
