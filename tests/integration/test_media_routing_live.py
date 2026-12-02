import asyncio, json, sys
from pathlib import Path

sys.path.insert(0, "/app")
import httpx, runtime_config as c
from orchestrator import llm
from routing import Route, catalog, selection, conversation
from attachments import references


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
        image = "https://example.test/media/jobs/" + "a" * 32 + "/result.png?key=private"
        history = [
            {"role": "user", "content": "Zeichne ein Diagramm mit Browser, Anwendung und Cache."},
            {"role": "assistant", "content": f"![Generated image]({image})"},
            {"role": "user", "content": "Welche Aufgabe hat ein Cache allgemein?"},
            {"role": "assistant", "content": "Ein Cache hält häufig benötigte Daten bereit."},
        ]
        followups = [
            (
                "Entferne den Pfeil vom Browser zum Cache. Verbinde stattdessen die Anwendung mit dem Cache.",
                "media",
                "image",
            ),
            ("Färbe nur den Cache grün. Lass alles andere unverändert.", "media", "image"),
            ("Lies mir die Beschriftungen im Bild vor, als Text.", "media", "analysis"),
            ("Erkläre allgemein, was ein Cache-Hit ist.", "general", None),
            (
                "Schreibe nur einen Prompt für ein neues Diagramm, noch kein Bild erzeugen.",
                "general",
                None,
            ),
        ]
        cases = [(q, task, kind, []) for q, task, kind in cases]
        cases += [(q, task, kind, history) for q, task, kind in followups]
        cases.append(
            (
                "Versuche es erneut: Färbe nur den Cache grün.",
                "media",
                "image",
                history
                + [
                    {"role": "user", "content": "Färbe den Cache grün."},
                    {"role": "assistant", "content": "Ich habe keine Bildwerkzeuge zur Verfügung."},
                ],
            )
        )
        async with httpx.AsyncClient(timeout=180) as client:
            for question, task, kind, previous in cases:
                messages = [*previous, {"role": "user", "content": question}]
                image_count = len(references(messages, c.current().settings.limits.history_turns))
                raw, _ = await llm(
                    client,
                    [
                        {
                            "role": "system",
                            "content": prompt
                            + "\nAVAILABLE REFERENCE IMAGES: "
                            + str(image_count)
                            + " (most recent upload or generated image; use only when the current task needs it).",
                        },
                        *conversation(messages, c.current().settings.limits.history_turns),
                    ],
                    stage="planning",
                    schema=Route.model_json_schema(),
                )
                route = Route.model_validate_json(raw)
                plugins, sources, _ = selection(route)
                print(json.dumps(route.model_dump(), ensure_ascii=False), flush=True)
                assert route.task == task, (question, route.model_dump())
                if kind:
                    assert route.media and route.media[0].kind == kind
                    if previous:
                        assert route.media[0].use_image and route.uses_history
                        assert route.media[0].aspect == "source"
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
