"""Data-driven conversation diagnostics. These checks never become model input."""

import difflib, re


def visible_body(text):
    return " ".join(re.split(r"(?i)gelesene quellen\s*:", text, maxsplit=1)[0].casefold().split())


def check_turn(case, index, content, trace, previous=None):
    specs = case.get("turn_checks", [])
    if index >= len(specs):
        return None
    spec = specs[index]
    out = {
        "turn": index + 1,
        "label": spec["label"],
        "checks": {},
        "manual_rubric": spec.get("rubric", []),
        "factual_accuracy": None,
    }
    checks = out["checks"]
    text = re.sub(r"\\\s*\n", " ", content)
    if spec.get("no_repeat"):
        if previous is not None:
            current = visible_body(content)
            before = visible_body(previous)
            ratio = difflib.SequenceMatcher(None, before[:8000], current[:8000]).ratio()
            out["similarity_to_previous"] = round(ratio, 4)
            checks["not_repeating_previous_answer"] = ratio < 0.85
        else:
            checks["not_repeating_previous_answer"] = None
    if "terraform_code_expected" in spec:
        value = trace.get("plan", {}).get("code")
        checks["planner_output_type"] = (
            None if not isinstance(value, bool) else value is spec["terraform_code_expected"]
        )
    for criterion in spec.get("patterns", []):
        matches = [bool(re.search(pattern, text, re.I | re.S)) for pattern in criterion["any"]]
        value = any(matches)
        if criterion.get("absent"):
            value = not value
        checks[criterion["id"]] = value
    for order in spec.get("order", []):
        first = re.search(order["before"], text, re.I)
        last = re.search(order["after"], text, re.I)
        checks[order["id"]] = bool(first and last and first.start() < last.start())
    for criterion in spec.get("question_patterns", []):
        question = trace.get("question", "")
        checks[criterion["id"]] = (
            bool(re.search(criterion["pattern"], question, re.I)) if question else None
        )
    considered = [v for v in checks.values() if v is not None]
    out["minimum_checks_passed"] = all(considered) if considered else None
    out["failed_checks"] = [k for k, v in checks.items() if v is False]
    return out


def reference_case(case, index):
    specs = case.get("turn_checks", [])
    if index < len(specs) and specs[index].get("reference_sources"):
        return {**case, "reference_sources": specs[index]["reference_sources"]}
    return case
