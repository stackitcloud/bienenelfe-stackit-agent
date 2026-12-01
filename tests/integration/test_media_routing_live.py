import asyncio, json, sys
from pathlib import Path

sys.path.insert(0, "/app")
import httpx, runtime_config as c
from orchestrator import llm
from routing import Route, catalog, selection


async def main():
    with c.bind(c.current()):
        prompt = (
            c.render(c.current().texts["planner"], query_limit=c.current().settings.limits.queries)
            + "\nAVAILABLE CAPABILITIES:\n"
            + json.dumps(catalog(), ensure_ascii=False)
        )
        cases = [
            (
                "Erzeuge ein fotorealistisches Bild eines Kolibris vor einer blauen Blume.",
                "media",
                "image",
            ),
            (
                "Erstelle ein 3 Sekunden langes Video: Ein roter Papierflieger gleitet durch einen hellen Raum.",
                "media",
                "video",
            ),
            ("Erkläre mir kurz, was ein Bildgenerierungsmodell macht.", "general", None),
            ("Schreibe mir ein Drehbuch für ein Video über einen Kolibri.", "general", None),
        ]
        async with httpx.AsyncClient(timeout=180) as client:
            for question, task, kind in cases:
                raw, _ = await llm(
                    client,
                    [{"role": "system", "content": prompt}, {"role": "user", "content": question}],
                    stage="planning",
                    schema=Route.model_json_schema(),
                )
                route = Route.model_validate_json(raw)
                plugins, sources, _ = selection(route)
                print(json.dumps(route.model_dump(), ensure_ascii=False), flush=True)
                assert route.task == task, (question, route.model_dump())
                if kind:
                    assert route.media and route.media[0].kind == kind
                else:
                    assert not plugins and not sources
                print(
                    json.dumps(
                        {
                            "question": question,
                            "task": route.task,
                            "media": [v.model_dump() for v in route.media],
                            "plugins": plugins,
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )


asyncio.run(main())
