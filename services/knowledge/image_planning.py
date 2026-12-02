"""Build a renderer-independent plan from the current request, once per image."""

import json
import os
import sys
from pathlib import Path
import httpx
from pydantic import ValidationError
import runtime_config as config
from progress import report

# Local development uses the same canonical module that Docker copies into /app.
sys.path.append(str(Path(__file__).resolve().parents[1] / "contracts"))
from image_plan import ImagePlan, digest


async def prepare(client, spec, messages, references, token, trace):
    instruction = config.current().texts.get("image_plan")
    if not instruction:
        return None
    from orchestrator import llm
    from routing import planning_record

    previous = None
    if spec.use_image and references and references[0].startswith("https://"):
        base = os.environ.get("MEDIA_API_URL", "http://media:8093").rstrip("/")
        r = await client.post(
            base + "/plans/reference",
            json={"url": references[0]},
            headers={"Authorization": "Bearer " + token},
            timeout=15,
        )
        r.raise_for_status()
        previous = r.json().get("plan")
    state = planning_record(messages, len(references) if spec.use_image else 0)
    state.update(
        OPERATION="edit" if spec.use_image else "create", PREVIOUS_PLAN=previous, ASPECT=spec.aspect
    )
    await report("media", state="I am preparing the image plan and exact connections.")
    trace["limits"]["planning_calls"] += 2
    for attempt in range(2):
        trace["counts"]["planning_calls"] += 1
        raw, _ = await llm(
            client,
            [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json.dumps(state, ensure_ascii=False)},
            ],
            stage="planning",
            schema=ImagePlan.model_json_schema(),
            planning_tokens=4096,
        )
        try:
            plan = ImagePlan.model_validate_json(raw)
            if (plan.operation == "edit") != spec.use_image:
                raise ValueError("The plan must retain the selected create/edit operation")
            if previous:
                old = {n["label"]: n["id"] for n in previous["plan"]["nodes"]}
                if any(n.label in old and old[n.label] != n.id for n in plan.nodes):
                    raise ValueError(
                        "Reuse existing node IDs for unchanged labels from PREVIOUS_PLAN"
                    )
            trace.setdefault("image_plans", []).append(
                {"sha256": digest(plan), "representation": plan.representation, "scope": plan.scope}
            )
            return plan
        except ValueError as exc:
            if attempt:
                raise ValueError(
                    "The image plan could not be validated. No image was generated."
                ) from None
            state["VALIDATION_FEEDBACK"] = (
                [
                    e["msg"]
                    for e in exc.errors(
                        include_input=False, include_context=False, include_url=False
                    )
                ]
                if isinstance(exc, ValidationError)
                else [str(exc)]
            )
