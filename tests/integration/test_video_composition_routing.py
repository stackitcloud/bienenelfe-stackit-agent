"""Exercise automatic film planning and optional user controls with the real model."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch
import runtime_config as config
from orchestrator import run


async def capture(payload, route, trace, backend):
    assert config.capability("video_generation")
    assert config.capability("video_composition")
    return route


async def main():
    cases = [
        (
            "automatic",
            "Erzeuge einen 30-sekündigen Film über einen sonnigen Tag am Meer mit ruhiger Musik. Entscheide selbst, wie du den Film aufbaust.",
        ),
        (
            "controlled",
            "Erzeuge einen 12-sekündigen Film im Hochformat mit genau drei Szenen: Morgensonne, ein Segelboot, Abendlicht. Nutze weiche Übergänge, ohne Ton.",
        ),
        (
            "continuation",
            "Erzeuge einen 12-sekündigen Film eines ruhig fließenden Baches. Führe dieselbe Aufnahme über die gesamte Zeit fort, ohne Szenenwechsel und ohne Musik.",
        ),
        ("over_limit", "Erzeuge einen 61-sekündigen Film eines Bienenelfes."),
    ]
    with config.bind(config.current()), patch("media_client.generate", side_effect=capture):
        for name, prompt in cases:
            route = await run(
                {"messages": [{"role": "user", "content": prompt}]}, SimpleNamespace()
            )
            assert route.task == "media" and len(route.media) == 1
            spec = route.media[0]
            assert spec.kind == "video" and spec.sequence and not spec.use_video
            if name == "automatic":
                assert spec.seconds == 30 and spec.scene_count == 3 and len(spec.scenes) == 3
                assert spec.music_prompt
            elif name == "controlled":
                assert spec.seconds == 12 and spec.scene_count == 3 and len(spec.scenes) == 3
                assert (
                    spec.aspect == "portrait"
                    and spec.transition == "fade"
                    and spec.continuity == "scenes"
                ), spec
                assert not spec.music_prompt and not spec.speech_text
            elif name == "continuation":
                assert (
                    spec.seconds == 12 and spec.continuity == "continue" and len(spec.scenes) == 2
                ), spec
            else:
                assert spec.seconds == 61 and not spec.scenes
            print(
                json.dumps(
                    {"case": name, "result": "PASS", "request": spec.model_dump()},
                    ensure_ascii=False,
                ),
                flush=True,
            )


asyncio.run(main())
