"""Exercise the real planner/preparer without starting GPU jobs."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch
import runtime_config as config
from orchestrator import run


async def capture(payload, route, trace, backend):
    for spec in route.media:
        assert config.capability(spec.kind + "_generation"), spec.kind
        if spec.speech_text:
            assert config.capability("speech_generation")
        if spec.music_prompt:
            assert config.capability("music_generation")
    return route


async def main():
    text = "Willkommen bei unserem gemeinsamen Test."
    cases = [
        (
            "speech",
            [
                {
                    "role": "user",
                    "content": f'Erzeuge eine deutsche Audiodatei. Sprich exakt: "{text}"',
                }
            ],
        ),
        (
            "music",
            [
                {
                    "role": "user",
                    "content": "Erzeuge 30 Sekunden ruhige instrumentale Klaviermusik ohne Gesang.",
                }
            ],
        ),
        (
            "combined",
            [
                {
                    "role": "user",
                    "content": 'Erstelle einen 10 Sekunden langen Film: Ein Segelboot auf ruhigem Wasser. Mit leiser Klaviermusik und deutscher Sprecherstimme: "Ein ruhiger Morgen auf dem Wasser."',
                }
            ],
        ),
        (
            "followup",
            [
                {"role": "user", "content": "Erzeuge ein Video eines Vogels."},
                {
                    "role": "assistant",
                    "content": "[Generated video available for soundtrack editing]",
                },
                {
                    "role": "user",
                    "content": "Unterlege dieses Video mit ruhiger Gitarrenmusik. Lass die Bilder unverändert.",
                },
            ],
        ),
        (
            "lyrics",
            [
                {
                    "role": "user",
                    "content": 'Erzeuge einen 20 Sekunden langen Popsong auf Deutsch mit diesem gesungenen Text: "Heute scheint die Sonne, wir gehen hinaus."',
                }
            ],
        ),
    ]
    with config.bind(config.current()), patch("media_client.generate", side_effect=capture):
        for name, messages in cases:
            route = await run({"messages": messages}, SimpleNamespace())
            assert route.task == "media" and len(route.media) == 1, name
            spec = route.media[0]
            if name == "speech":
                assert (
                    spec.kind == "speech" and spec.speech_text == text and not spec.music_prompt
                ), spec
            elif name == "music":
                assert (
                    spec.kind == "music"
                    and spec.music_prompt
                    and spec.seconds == 30
                    and not spec.music_lyrics
                    and not spec.speech_text
                ), spec
            elif name == "combined":
                assert (
                    spec.kind == "video"
                    and spec.seconds == 10
                    and spec.music_prompt
                    and spec.speech_text == "Ein ruhiger Morgen auf dem Wasser."
                ), spec
            elif name == "followup":
                assert (
                    spec.kind == "video"
                    and spec.use_video
                    and not spec.use_image
                    and spec.music_prompt
                    and not spec.speech_text
                ), spec
            else:
                assert (
                    spec.kind == "music"
                    and spec.seconds == 20
                    and spec.music_lyrics == "Heute scheint die Sonne, wir gehen hinaus."
                    and not spec.speech_text
                ), spec
            print(
                json.dumps(
                    {"case": name, "result": "PASS", "request": spec.model_dump()},
                    ensure_ascii=False,
                ),
                flush=True,
            )


asyncio.run(main())
