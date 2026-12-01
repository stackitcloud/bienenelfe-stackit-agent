"""Schema-driven HCL normalization; no question routing or answer templates."""

import json, re
import hcl2

META = ("__start_line__", "__end_line__")


def normalize(code, schema, beta_types):
    tree = hcl2.loads(code, with_meta=True)
    changes = []

    def api_id(target, field):
        attrs = (
            (
                schema["resource_schemas"].get(target)
                or schema["data_source_schemas"].get(target)
                or {}
            )
            .get("block", {})
            .get("attributes", {})
        )
        expected = (
            field[:-1]
            if field.endswith("_ids")
            else (field[:-1] + "_id" if field.endswith("_interfaces") else field)
        )
        own = target.removeprefix("stackit_") + "_id"
        candidates = [
            key
            for key, spec in attrs.items()
            if key.endswith("_id")
            and key != "project_id"
            and spec.get("computed")
            and not spec.get("optional")
        ]
        return (
            expected
            if expected in attrs
            else (own if own in attrs else (candidates[0] if len(candidates) == 1 else None))
        )

    def references(value, field):
        if not field.endswith(("_id", "_ids", "_interfaces")):
            return value
        if isinstance(value, str):
            match = re.fullmatch(r"\$\{((?:data\.)?(stackit_\w+)\.[\w-]+)\.id\}", value)
            if match:
                attr = api_id(match[2], field)
                if attr:
                    changes.append(match[1] + ".id -> ." + attr)
                    return "${" + match[1] + "." + attr + "}"
        elif isinstance(value, list):
            return [references(child, field) for child in value]
        return value

    def visit(config, block, path):
        for name, spec in block.get("attributes", {}).items():
            if name not in config:
                continue
            value = config[name]
            nested = spec.get("nested_type")
            if nested:
                if (
                    nested["nesting_mode"] == "single"
                    and isinstance(value, list)
                    and len(value) == 1
                    and isinstance(value[0], dict)
                ):
                    value = config[name] = value[0]
                    changes.append(path + "." + name + ": block -> object attribute")
                children = [value] if nested["nesting_mode"] == "single" else value
                if isinstance(children, list):
                    for child in children:
                        if isinstance(child, dict):
                            if nested["nesting_mode"] != "single" and any(
                                key in child for key in META
                            ):
                                changes.append(
                                    path + "." + name + ": block -> list of object attributes"
                                )
                            for key in META:
                                child.pop(key, None)
                            visit(child, {"attributes": nested["attributes"]}, path + "." + name)
            else:
                config[name] = references(value, name)
        for name, spec in block.get("block_types", {}).items():
            for child in config.get(name, []):
                if isinstance(child, dict):
                    visit(child, spec["block"], path + "." + name)

    used = set()
    for kind, key in [("resource", "resource_schemas"), ("data", "data_source_schemas")]:
        for block in tree.get(kind, []):
            for name, objects in block.items():
                used.add(name)
                if name not in schema[key]:
                    continue
                for label, config in objects.items():
                    visit(config, schema[key][name]["block"], kind + "." + name + "." + label)
    if used & set(beta_types):
        configs = [b["stackit"] for b in tree.get("provider", []) if "stackit" in b]
        # Explicit false is a caller constraint, never override it.
        if not configs:
            tree.setdefault("provider", []).append(
                {"stackit": {"enable_beta_resources": True, "__start_line__": 0, "__end_line__": 0}}
            )
            changes.append("Enable documented beta types in provider")
        elif "enable_beta_resources" not in configs[0]:
            configs[0]["enable_beta_resources"] = True
            changes.append("Enable documented beta types in provider")
    if not changes:
        return code, []
    for block in tree.get("variable", []):
        for config in block.values():
            if config.get("type") in ("string", "number", "bool", "any"):
                config["type"] = "${" + config["type"] + "}"
    rendered = hcl2.writes(hcl2.reverse_transform(tree))
    # Round trip before handing it to OpenTofu; never validate a different text
    # from the normalized code returned to the caller.
    hcl2.loads(rendered)
    return rendered, changes
