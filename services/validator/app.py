"""Offline HCL validation. No cloud credentials, downloads, plans or applies."""

import json, os, re, subprocess, tempfile, threading
from pathlib import Path
import hcl2
from normalize import normalize
from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI()
gate = threading.Lock()
SCHEMA = next(
    iter(json.loads(Path("/app/provider-schema.json").read_text())["provider_schemas"].values())
)


class Input(BaseModel):
    code: str = Field(max_length=100000)
    beta_types: list[str] = Field(default_factory=list, max_length=20)


@app.get("/health")
def health():
    return {"status": "ok"}


def schema_errors(parsed):
    errors = []

    def check(config, block, path):
        attrs = block.get("attributes", {})
        blocks = block.get("block_types", {})
        for name in config:
            if (
                name not in attrs
                and name not in blocks
                and name
                not in (
                    "depends_on",
                    "count",
                    "for_each",
                    "lifecycle",
                    "provider",
                    "dynamic",
                    "alias",
                )
            ):
                errors.append(path + ": unsupported argument " + name)
        for name, a in attrs.items():
            if a.get("required") and name not in config:
                errors.append(path + ": missing required argument " + name)
            if name not in config:
                continue
            value = config[name]
            # STACKIT's Terraform .id is often composite. Prefer a matching
            # explicit API identifier when assigning another resource's *_id.
            expected = (
                name[:-1]
                if name.endswith("_ids")
                else (name[:-1] + "_id" if name.endswith("_interfaces") else name)
            )
            for target in (
                re.findall(r"\b(stackit_\w+)\.[\w-]+\.id\b", json.dumps(value))
                if name.endswith(("_id", "_ids", "_interfaces"))
                else []
            ):
                target_schema = (
                    (
                        SCHEMA["resource_schemas"].get(target)
                        or SCHEMA["data_source_schemas"].get(target)
                        or {}
                    )
                    .get("block", {})
                    .get("attributes", {})
                )
                own = target.removeprefix("stackit_") + "_id"
                candidates = [
                    key
                    for key, spec in target_schema.items()
                    if key.endswith("_id")
                    and key != "project_id"
                    and spec.get("computed")
                    and not spec.get("optional")
                ]
                replacement = (
                    expected
                    if expected in target_schema
                    else (
                        own
                        if own in target_schema
                        else (candidates[0] if len(candidates) == 1 else None)
                    )
                )
                if replacement:
                    errors.append(
                        path
                        + "."
                        + name
                        + ": reference "
                        + target
                        + ".<name>."
                        + replacement
                        + " instead of composite Terraform .id"
                    )
            if a.get("computed") and not a.get("optional") and not a.get("required"):
                errors.append(path + "." + name + ": read-only attribute cannot be configured")
            nested = a.get("nested_type")
            if nested:
                if nested["nesting_mode"] == "single":
                    if isinstance(value, list):
                        errors.append(
                            path
                            + "."
                            + name
                            + ": object ATTRIBUTE requires "
                            + name
                            + " = { ... }, not a nested block"
                        )
                        value = value[0] if value else {}
                    if isinstance(value, dict):
                        check(value, {"attributes": nested["attributes"]}, path + "." + name)
                elif isinstance(value, list):
                    for child in value:
                        if isinstance(child, dict):
                            check(
                                child,
                                {"attributes": nested["attributes"]},
                                path + "." + name + "[]",
                            )
        for name, a in blocks.items():
            for child in config.get(name, []):
                if isinstance(child, dict):
                    check(child, a["block"], path + "." + name)

    for config in parsed.get("provider", []):
        for name, values in config.items():
            if name == "stackit":
                check(values, SCHEMA["provider"]["block"], "provider.stackit")
    for kind, key in [("resource", "resource_schemas"), ("data", "data_source_schemas")]:
        for block in parsed.get(kind, []):
            for name, objects in block.items():
                if name not in SCHEMA[key]:
                    errors.append(kind + "." + name + ": unknown type")
                    continue
                for label, config in objects.items():
                    check(config, SCHEMA[key][name]["block"], kind + "." + name + "." + label)
    return errors


@app.post("/validate")
def validate(body: Input):
    try:
        code, changes = normalize(body.code, SCHEMA, body.beta_types)
        parsed = hcl2.loads(code)
        # Only the pinned, locally shipped provider may execute. Never fetch
        # modules, backends or additional providers from generated input.
        if set(parsed) - {
            "terraform",
            "provider",
            "resource",
            "data",
            "variable",
            "locals",
            "output",
            "check",
            "moved",
        }:
            raise ValueError("Unsupported top-level block (modules and imports are disabled)")
        for block in parsed.get("terraform", []):
            if set(block) - {"required_version", "required_providers"}:
                raise ValueError("Backends and cloud configuration are disabled")
            for providers in block.get("required_providers", []):
                if set(providers) - {"stackit"}:
                    raise ValueError(
                        "Only stackitcloud/stackit is available for offline validation"
                    )
                spec = providers.get("stackit", {})
                if spec.get("source") != "stackitcloud/stackit":
                    raise ValueError("Provider source must be stackitcloud/stackit")
        for block in parsed.get("provider", []):
            if set(block) - {"stackit"}:
                raise ValueError("Only the STACKIT provider is supported by this validator")
        for kind in ("resource", "data"):
            for block in parsed.get(kind, []):
                if any(not name.startswith("stackit_") for name in block):
                    raise ValueError("Only STACKIT resources/data sources may be validated")

        def inspect(value):
            if isinstance(value, dict):
                if {"provisioner", "connection"} & set(value):
                    raise ValueError("Provisioners and connection blocks are disabled")
                for child in value.values():
                    inspect(child)
            elif isinstance(value, list):
                for child in value:
                    inspect(child)

        inspect(parsed)
        errors = schema_errors(parsed)
        used = {
            name
            for kind in ("resource", "data")
            for block in parsed.get(kind, [])
            for name in block
        }
        beta = used & set(body.beta_types)
        enabled = any(
            config.get("stackit", {}).get("enable_beta_resources")
            for config in parsed.get("provider", [])
        )
        if beta and not enabled:
            errors.append(
                "Provider enable_beta_resources = true is required by documented beta types: "
                + ", ".join(sorted(beta))
            )
        if errors:
            return {
                "valid": False,
                "stage": "schema",
                "diagnostics": [{"summary": error} for error in errors[:30]],
                "normalized_code": code,
                "normalizations": changes,
            }
        with gate, tempfile.TemporaryDirectory(prefix="validate-") as folder:
            path = Path(folder)
            (path / "main.tf").write_text(code)
            env = {
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": folder,
                "TF_IN_AUTOMATION": "1",
                "TF_INPUT": "0",
                "CHECKPOINT_DISABLE": "1",
                "TF_CLI_CONFIG_FILE": str(path / "cli.tfrc"),
            }
            (path / "cli.tfrc").write_text(
                'provider_installation { filesystem_mirror { path="/plugins" } }\ndisable_checkpoint = true\n'
            )
            initialized = subprocess.run(
                ["tofu", "init", "-backend=false", "-input=false", "-no-color"],
                cwd=folder,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if initialized.returncode:
                return {
                    "valid": False,
                    "stage": "init",
                    "diagnostics": [{"summary": initialized.stderr[-5000:]}],
                }
            checked = subprocess.run(
                ["tofu", "validate", "-json", "-no-color"],
                cwd=folder,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            result = json.loads(checked.stdout)
            return {
                **{
                    key: result.get(key)
                    for key in ("valid", "error_count", "warning_count", "diagnostics")
                },
                "normalized_code": code,
                "normalizations": changes,
            }
    except Exception as exc:
        return {"valid": False, "stage": "input", "diagnostics": [{"summary": str(exc)[:2000]}]}
