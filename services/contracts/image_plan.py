"""Renderer-independent image/diagram contract v1. No model or GPU dependencies."""

import hashlib
import json
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Node(Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")
    label: str = Field(min_length=1, max_length=100)
    action: Literal["keep", "add", "remove"] = "keep"


class Connection(Strict):
    source: str = Field(min_length=1, max_length=48)
    target: str = Field(min_length=1, max_length=48)
    label: str = Field(default="", max_length=100)
    direction: Literal["forward", "both", "none"] = "forward"


class ImagePlan(Strict):
    schema_version: Literal["1.0"] = "1.0"
    operation: Literal["create", "edit"]
    representation: Literal["illustration", "diagram"]
    scope: Literal["complete", "patch"]
    description: str = Field(min_length=3, max_length=1800)
    nodes: list[Node] = Field(default_factory=list, max_length=16)
    connections: list[Connection] = Field(default_factory=list, max_length=24)
    remove_connections: list[Connection] = Field(default_factory=list, max_length=12)
    preserve: list[str] = Field(default_factory=list, max_length=8)
    style: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def coherent(self):
        if (self.operation == "edit") != (self.scope == "patch"):
            raise ValueError("An edit is a patch; a new image is a complete plan")
        ids = [n.id for n in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError("Node IDs must be unique")
        removed = {n.id for n in self.nodes if n.action == "remove"}
        if self.operation == "create" and (removed or self.remove_connections):
            raise ValueError("A new diagram cannot remove existing elements")
        if self.representation == "illustration" and (
            ids or self.connections or self.remove_connections
        ):
            raise ValueError("Illustrations have no diagram graph")
        if self.representation == "diagram" and not ids:
            raise ValueError("A diagram requires named nodes")
        required = set()
        for edge in [*self.connections, *self.remove_connections]:
            if edge.source not in ids or edge.target not in ids or edge.source == edge.target:
                raise ValueError("Connections require two distinct known node IDs")
        for edge in self.connections:
            if removed.intersection((edge.source, edge.target)):
                raise ValueError("A required connection cannot reference a removed node")
            pair = frozenset((edge.source, edge.target))
            if pair in required:
                raise ValueError("Duplicate connections are not supported")
            required.add(pair)
        forbidden = {frozenset((e.source, e.target)) for e in self.remove_connections}
        if required.intersection(forbidden):
            raise ValueError("A connection cannot be required and forbidden")
        if any(len(s) > 250 for s in self.preserve):
            raise ValueError("Preservation constraints are limited to 250 characters each")
        return self


def digest(plan):
    value = json.dumps(plan.model_dump(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def checks(plan):
    """Stable check IDs make vision verdicts auditable without trusting free text."""
    labels = {n.id: n.label for n in plan.nodes}
    out = [
        {
            "id": "node:" + n.id,
            "requirement": (
                f"A visible existing component identified by {json.dumps(n.label)}; the name may be part of a longer displayed label."
                if plan.operation == "edit" and n.action == "keep"
                else f"{'No box' if n.action == 'remove' else 'A visible box'} labeled {json.dumps(n.label)}."
            ),
        }
        for n in plan.nodes
    ]
    for i, edge in enumerate(plan.connections):
        relation = {
            "forward": "an arrow starting at {a} and ending at {b}",
            "both": "a bidirectional connection between {a} and {b}",
            "none": "a connection without arrowheads between {a} and {b}",
        }[edge.direction]
        text = relation.format(a=json.dumps(labels[edge.source]), b=json.dumps(labels[edge.target]))
        out.append(
            {
                "id": f"connection:{i}",
                "requirement": "There is "
                + text
                + (f", labeled {json.dumps(edge.label)}." if edge.label else "."),
            }
        )
    for i, edge in enumerate(plan.remove_connections):
        out.append(
            {
                "id": f"remove:{i}",
                "requirement": f"No connection in either direction between {json.dumps(labels[edge.source])} and {json.dumps(labels[edge.target])}.",
            }
        )
    if plan.scope == "complete":
        out.append(
            {
                "id": "topology",
                "requirement": "No unrequested connections between the named components.",
            }
        )
    if plan.operation == "edit":
        out.append(
            {
                "id": "preservation",
                "requirement": "Compared with the original reference, unmentioned components, labels, connections and layout are preserved, except explicitly requested changes. "
                + " ".join(plan.preserve),
            }
        )
    return out


def compile_prompt(plan, focus=()):
    """Deterministic handoff: a renderer may not rewrite the graph or edit scope."""
    lines = [
        "Edit the supplied reference image." if plan.operation == "edit" else "Create a new image."
    ]
    lines.append("Requested subject or local change: " + plan.description)
    if plan.representation == "diagram":
        lines.append(
            "Draw a clear diagram. The following components and exact connections define its content."
        )
        for node in plan.nodes:
            lines.append(
                f"PRESERVE existing component identified by {json.dumps(node.label, ensure_ascii=False)} (ID {node.id}); do not rename it if its displayed label is longer."
                if plan.operation == "edit" and node.action == "keep"
                else f"{node.action.upper()} component with exact label {json.dumps(node.label, ensure_ascii=False)} (ID {node.id})."
            )
        lines += [
            c["requirement"] for c in checks(plan) if c["id"].startswith(("connection:", "remove:"))
        ]
        if plan.scope == "complete":
            lines.append(
                "Draw only the listed components and connections. Do not invent extra links."
            )
    if plan.operation == "edit":
        lines.append(
            "This is a local correction, not a simplified redraw. Preserve all unmentioned components, text, connections, positions, proportions and style of the original reference."
        )
    lines += plan.preserve
    if plan.style:
        lines.append("Visual style: " + plan.style)
    emphasis = [c["requirement"] for c in checks(plan) if c["id"] in focus]
    if emphasis:
        lines.append(
            "Pay particular attention to these unchanged requirements: " + " ".join(emphasis)
        )
    return "\n".join(lines)


def envelope(plan, references=()):
    return {
        "schema_version": "1.0",
        "sha256": digest(plan),
        "plan": plan.model_dump(),
        "references": list(references),
    }


def assess_review(raw, expected):
    """Malformed/incomplete/unreadable reviews never become a pass."""
    try:
        result = json.loads(
            raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        )
        rows = result["checks"]
        ids = [r["id"] for r in rows]
        if set(ids) != {c["id"] for c in expected} or len(ids) != len(set(ids)):
            raise ValueError("Incomplete review")
        if any(
            r["verdict"] not in ("pass", "fail", "uncertain")
            or not isinstance(r.get("observation"), str)
            for r in rows
        ):
            raise ValueError("Invalid review")
        rows = [
            {"id": r["id"], "verdict": r["verdict"], "observation": r["observation"][:600]}
            for r in rows
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        rows = [
            {
                "id": c["id"],
                "verdict": "uncertain",
                "observation": "The visual review could not be parsed completely.",
            }
            for c in expected
        ]
    status = (
        "fail"
        if any(r["verdict"] == "fail" for r in rows)
        else "uncertain"
        if any(r["verdict"] == "uncertain" for r in rows)
        else "pass"
    )
    return {"status": status, "checks": rows, "automated": True}


class ObservedNode(Strict):
    id: str
    state: Literal["visible", "absent", "uncertain"]


class DiagramObservation(Strict):
    nodes: list[ObservedNode] = Field(max_length=16)
    edges: list[Connection] = Field(max_length=64)
    complete: bool
    before_edges: list[Connection] = Field(default_factory=list, max_length=64)
    before_complete: bool = False
    preservation: Literal["pass", "fail", "uncertain"] = "uncertain"
    observation: str = Field(default="", max_length=600)


def assess_observation(raw, plan):
    """Compare a blind visual inventory to the plan in code, not in the vision prompt."""
    expected = checks(plan)
    try:
        observed = DiagramObservation.model_validate_json(
            raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        )
        ids = {n.id for n in plan.nodes}
        if {n.id for n in observed.nodes} != ids or len(observed.nodes) != len(ids):
            raise ValueError("Incomplete node inventory")
        for edges in (observed.edges, observed.before_edges):
            if any(
                e.source not in ids or e.target not in ids or e.source == e.target for e in edges
            ):
                raise ValueError("Unknown observed endpoint")
            if len({frozenset((e.source, e.target)) for e in edges}) != len(edges):
                raise ValueError("Ambiguous duplicate observation")
    except (ValueError, TypeError, AttributeError):
        return assess_review("", expected)

    rows = []

    def add(ident, verdict, observation):
        rows.append(dict(id=ident, verdict=verdict, observation=observation))

    states = {n.id: n.state for n in observed.nodes}
    for node in plan.nodes:
        state = states[node.id]
        ok = state == ("absent" if node.action == "remove" else "visible")
        add(
            "node:" + node.id,
            "uncertain" if state == "uncertain" else "pass" if ok else "fail",
            f"{node.label}: {state} in the visual inventory.",
        )

    def pair(e):
        return frozenset((e.source, e.target))

    edges = {pair(e): e for e in observed.edges}
    labels = {n.id: n.label for n in plan.nodes}
    for i, wanted in enumerate(plan.connections):
        actual = edges.get(pair(wanted))
        matches = (
            actual
            and (
                (actual.direction == "both" and wanted.direction in ("both", "forward"))
                or (actual.direction == wanted.direction == "none")
                or (
                    actual.direction == wanted.direction == "forward"
                    and actual.source == wanted.source
                )
            )
            and (not wanted.label or actual.label == wanted.label)
        )
        verdict = "pass" if matches else "fail" if observed.complete else "uncertain"
        detail = (
            f"Observed {labels[actual.source]} → {labels[actual.target]} ({actual.direction})."
            if actual
            else "No matching connection was identified in the visual inventory."
        )
        add(
            f"connection:{i}",
            verdict,
            f"Required {labels[wanted.source]} → {labels[wanted.target]}. " + detail,
        )
    for i, forbidden in enumerate(plan.remove_connections):
        actual = edges.get(pair(forbidden))
        add(
            f"remove:{i}",
            "fail" if actual else "pass" if observed.complete else "uncertain",
            f"Connection between {labels[forbidden.source]} and {labels[forbidden.target]}: "
            + ("still visible." if actual else "not identified in the visual inventory."),
        )
    if plan.scope == "complete":
        extra = set(edges) - {pair(e) for e in plan.connections}
        add(
            "topology",
            "fail" if extra else "pass" if observed.complete else "uncertain",
            "Unexpected connections were observed."
            if extra
            else "No additional connections between the named components were identified.",
        )
    else:
        verdict = observed.preservation
        detail = observed.observation or "Preservation was not described."
        if not observed.observation:
            verdict = "uncertain"
        allowed = {pair(e) for e in [*plan.connections, *plan.remove_connections]}

        def unchanged(edges):
            return {
                json.dumps(e.model_dump(), sort_keys=True) for e in edges if pair(e) not in allowed
            }

        if observed.complete and observed.before_complete:
            if unchanged(observed.edges) != unchanged(observed.before_edges):
                verdict = "fail"
                detail = (
                    "The visual inventories differ on connections outside the requested change."
                )
        elif verdict != "fail":
            verdict = "uncertain"
        add("preservation", verdict, detail)
    result = assess_review(json.dumps({"checks": rows}), expected)
    result["method"] = "blind_graph_inventory"
    result["observed_graph"] = observed.model_dump()
    return result
