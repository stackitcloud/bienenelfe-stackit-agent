"""Prepare selected media and soundtracks separately from capability selection."""

import json
import re
from pydantic import BaseModel, ConfigDict, Field
import runtime_config as config
from progress import report
from routing import SpeechLanguage, SpeechVoice


class PreparedMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=3, max_length=2500)
    seconds: int = Field(ge=1, le=86400)
    preserve_appearance: bool = Field(
        description="True when this reference-video request asks to keep subjects or faces unchanged; false for transformations or non-video tasks. Decide from the actual user request, not the draft flag."
    )

    speech_text: str = Field(max_length=1500)
    speech_language: SpeechLanguage
    speech_voice: SpeechVoice
    speech_style: str = Field(max_length=300)
    music_prompt: str = Field(max_length=1000)
    music_lyrics: str = Field(max_length=2000)


def explicit_duration(messages, uses_history):
    """Protect numeric control values from paraphrasing (English/German).

    Only actual user turns are authoritative. History is consulted only for
    a routed follow-up; ambiguous multiple durations remain model-handled.
    """
    users = [m["content"] for m in messages if m.get("role") == "user"]
    for text in reversed(users if uses_history else users[-1:]):
        matches = re.findall(
            r"(?<![\d.,])(\d+)\s*[-–]?\s*(seconds?|secs?|s|sekunden?|sek|sekündig\w*|minutes?|mins?|minuten?)\b",
            text,
            flags=re.IGNORECASE,
        )
        if matches:
            values = {
                int(number) * (60 if unit.lower().startswith("min") else 1)
                for number, unit in matches
            }
            return values.pop() if len(values) == 1 else None
    return None


async def prepare(client, route, messages):
    from orchestrator import llm

    instruction = config.current().texts.get("media_prepare")
    if not instruction:
        return route
    items = []
    duration = (
        explicit_duration(messages, route.uses_history)
        if len(route.media) == 1
        and route.media[0].kind in ("video", "music")
        and not route.media[0].use_video
        else None
    )
    for spec in route.media:
        if spec.kind == "analysis":
            items.append(spec)
            continue
        await report(
            "media",
            state="I am preparing the media description, requested audio and duration.",
        )
        raw, _ = await llm(
            client,
            [
                {"role": "system", "content": instruction},
                *messages,
                {
                    "role": "user",
                    "content": "Selected operation to prepare: " + json.dumps(spec.model_dump()),
                },
            ],
            stage="planning",
            schema=PreparedMedia.model_json_schema(),
        )
        value = PreparedMedia.model_validate_json(raw)
        updates = value.model_dump()
        if spec.kind in ("video", "music") and duration is not None:
            updates["seconds"] = duration
        items.append(spec.model_copy(update=updates))
    return route.model_copy(update={"media": items})
