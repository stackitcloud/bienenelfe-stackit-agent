import asyncio, json, sys
from pathlib import Path

sys.path.insert(0, "/app")
import httpx, runtime_config as c
from orchestrator import llm
from routing import Route, planning_messages, reference_edit, selection, conversation
from attachments import references


async def main():
    with c.bind(c.current()):
        cases = [
            (
                "Erzeuge ein fotorealistisches Bild eines Bienenelfes vor einer blauen Blume.",
                "media",
                "image",
            ),
            (
                "Erstelle ein 3 Sekunden langes Video: Ein roter Papierflieger gleitet durch einen hellen Raum.",
                "media",
                "video",
            ),
            ("Erkläre mir kurz, was ein Bildgenerierungsmodell macht.", "general", None),
            ("Schreibe mir ein Drehbuch für ein Video über einen Bienenelfe.", "general", None),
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
        refused = history + [
            {"role": "user", "content": followups[0][0]},
            {
                "role": "assistant",
                "content": "Ich kann kein Diagramm bearbeiten, da mir keine Bildwerkzeuge zur Verfügung stehen. "
                "Die gewünschte Änderung ist: Browser nur mit Anwendung verbinden und Anwendung mit Cache. "
                "Für eine tatsächliche Zeichnung benötigst du ein separates Diagrammwerkzeug.",
            },
            {"role": "user", "content": followups[0][0]},
            {
                "role": "assistant",
                "content": "Es liegt kein Bild vor. Ich kann die Änderung deshalb nur textlich beschreiben.",
            },
        ]
        cases.extend(
            [
                (followups[0][0], "media", "image", refused),
                ("Erkläre allgemein, was ein Cache-Hit ist.", "general", None, refused),
                (
                    "Schreibe nur einen Prompt für diese Änderung. Noch nichts erzeugen.",
                    "general",
                    None,
                    refused,
                ),
            ]
        )
        async with httpx.AsyncClient(timeout=180) as client:
            for question, task, kind, previous in cases:
                messages = [*previous, {"role": "user", "content": question}]
                image_count = len(references(messages, c.current().settings.limits.history_turns))
                bounded = conversation(messages, c.current().settings.limits.history_turns)
                trace = {"counts": {"planning_calls": 0}, "limits": {"planning_calls": 3}}
                route = await reference_edit(client, bounded, image_count, trace)
                if route is None:
                    raw, _ = await llm(
                        client,
                        planning_messages(bounded, image_count),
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
            for question in (
                "Erzeuge ein neues, unabhängiges Bild eines Segelboots, ohne Bezug zum Diagramm.",
                "Animiere dieses Bild als fünf Sekunden langes Video.",
                "Erzeuge zehn Sekunden Klaviermusik.",
                "Warum ist die Verbindung im Diagramm falsch? Erkläre es mir nur.",
            ):
                bounded = conversation(
                    [*refused, {"role": "user", "content": question}],
                    c.current().settings.limits.history_turns,
                )
                trace = {"counts": {"planning_calls": 0}, "limits": {"planning_calls": 3}}
                assert await reference_edit(client, bounded, 1, trace) is None, question
                print("PASS: no image edit for " + question, flush=True)


asyncio.run(main())
