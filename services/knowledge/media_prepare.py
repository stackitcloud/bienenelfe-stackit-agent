"""Prepare selected media and soundtracks separately from capability selection."""

import json
import math
from typing import Annotated, Literal
import re
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model
import runtime_config as config
from progress import report
from routing import SpeechLanguage, SpeechVoice


class PreparedMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aspect: Literal["square", "landscape", "portrait", "source"] | None = None
    sequence: bool | None = None
    scene_count: int | None = Field(None, ge=0, le=100)
    transition: Literal["cut", "fade"] | None = None
    continuity: Literal["scenes", "continue"] | None = Field(
        None,
        description="Use continue only when the user explicitly requests one continuous shot. A fade or soft transition between distinct scenes still uses scenes.",
    )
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


def scene_requirements(spec, options):
    overlap = options.fade_seconds if spec.transition == "fade" else 0
    minimum = max(2, math.ceil((spec.seconds - overlap) / (options.clip_seconds - overlap)))
    return (spec.scene_count if spec.scene_count > 1 else minimum), minimum


async def prepare(client, route, messages, trace=None):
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
        if spec.kind in ("analysis", "image"):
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
        updates = value.model_dump(exclude_none=True)
        if spec.kind in ("video", "music") and duration is not None:
            updates["seconds"] = duration
        spec = spec.model_copy(update=updates)
        if spec.kind != "video" or spec.use_video:
            spec = spec.model_copy(update={"sequence": False, "scene_count": 0, "scenes": []})
        if (
            spec.kind == "video"
            and not spec.use_video
            and (spec.sequence or spec.seconds > 10 or spec.scene_count > 1)
        ):
            spec = spec.model_copy(update={"sequence": True})
            options = config.options("video_composition")
            if options and spec.seconds <= options.max_seconds:
                count, minimum = scene_requirements(spec, options)
                if minimum <= count <= min(options.max_scenes, spec.seconds):
                    plugin = config.capability("video_composition")
                    instruction = config.current().plugin_texts[plugin.id + ":planning"]
                    storyboard = create_model(
                        "Storyboard",
                        __config__=ConfigDict(extra="forbid"),
                        scenes=(
                            list[Annotated[str, Field(min_length=3, max_length=400)]],
                            Field(min_length=count, max_length=count),
                        ),
                    )
                    await report(
                        "media",
                        state="I am planning the scenes, transitions and shared soundtrack.",
                    )
                    scenes = []
                    for attempt in range(2):
                        if trace is not None:
                            trace["counts"]["planning_calls"] += 1
                            trace["limits"]["planning_calls"] += 1
                        prompt = instruction
                        if attempt:
                            prompt += "\nThe previous plan was incomplete. Return a complete JSON object with exactly the required number of short scene descriptions. Use one or two concise sentences per scene."
                        raw, _ = await llm(
                            client,
                            [
                                {"role": "system", "content": prompt},
                                *messages,
                                {
                                    "role": "user",
                                    "content": json.dumps(
                                        {"operation": spec.model_dump(), "required_scenes": count}
                                    ),
                                },
                            ],
                            stage="planning",
                            schema=storyboard.model_json_schema(),
                        )
                        try:
                            scenes = storyboard.model_validate_json(raw).scenes
                            break
                        except ValidationError:
                            continue
                    spec = spec.model_copy(update={"scenes": scenes, "scene_count": count})
        items.append(spec)
    return route.model_copy(update={"media": items})
