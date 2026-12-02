"""Exercise the shared image contract with the live text model, without GPU jobs."""

import asyncio
import httpx
import runtime_config as config
from image_planning import prepare
from routing import MediaRequest


async def run():
    cases = [
        ("illustration", "Erzeuge ein Foto eines roten Papierboots auf ruhigem Wasser.", False),
        (
            "diagram",
            "Zeichne ein Diagramm: Browser ist mit Anwendung verbunden. Anwendung ist mit Datenbank und Cache verbunden.",
            False,
        ),
        (
            "diagram",
            "Entferne im Diagramm den Pfeil vom Browser zum Cache. Verbinde stattdessen die Anwendung mit dem Cache. Alles andere bleibt unverändert.",
            True,
        ),
    ]
    with config.bind(config.current()):
        async with httpx.AsyncClient(timeout=180) as client:
            for representation, question, edit in cases:
                trace = {"counts": {"planning_calls": 0}, "limits": {"planning_calls": 3}}
                messages = (
                    [
                        {"role": "user", "content": "Zeichne ein Diagramm."},
                        {
                            "role": "assistant",
                            "content": "[Generated image available to image tools]",
                        },
                        {"role": "user", "content": question},
                    ]
                    if edit
                    else [{"role": "user", "content": question}]
                )
                spec = MediaRequest(
                    kind="image",
                    prompt=question,
                    use_image=edit,
                    aspect="source" if edit else "landscape",
                )
                plan = await prepare(
                    client,
                    spec,
                    messages,
                    ["data:image/png;base64,private"] if edit else [],
                    "test",
                    trace,
                )
                assert plan.representation == representation
                assert plan.scope == ("patch" if edit else "complete")
                if edit:
                    assert plan.connections and plan.remove_connections
                    assert all(n.action == "keep" for n in plan.nodes)
                elif representation == "diagram":
                    assert len(plan.nodes) == 4 and len(plan.connections) == 3
                print("PASS", representation, plan.operation, plan.model_dump_json(), flush=True)


asyncio.run(run())
