"""Keep image bytes out of the text model, routing context and diagnostic logs."""

import re, html
from urllib.parse import urlsplit

# Only the private media adapter may resolve these signed, local artifact links.
ARTIFACT = re.compile(
    r"https?://[^\s<>\[\]()]+/media/jobs/[a-f0-9]{32}/result\.png\?[^\s<>\[\]()]+"
)

VIDEO_ARTIFACT = re.compile(
    r"https?://[^\s<>\[\]()]+/media/jobs/[a-f0-9]{32}/result\.mp4\?[^\s<>\[\]()]+"
)
AUDIO_ARTIFACT = re.compile(
    r"https?://[^\s<>\[\]()]+/media/jobs/[a-f0-9]{32}/result\.wav\?[^\s<>\[\]()]+"
)


def message_images(message):
    content = message.get("content", [])
    if not isinstance(content, list):
        return []
    images = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") in ("image_url", "input_image"):
            value = part.get("image_url", {})
            url = value.get("url", "") if isinstance(value, dict) else value
            if isinstance(url, str) and url:
                images.append(url)
    return images


def text_content(message):
    content = message.get("content", "")
    if isinstance(content, list):
        text = "\n".join(
            p.get("text", "")
            for p in content
            if isinstance(p, dict)
            and p.get("type") in ("text", "input_text")
            and isinstance(p.get("text", ""), str)
        )
    else:
        text = content if isinstance(content, str) else ""
    count = len(message_images(message))
    if count:
        text += f"\n[Attached images: {count}. Pixels are available to image tools.]"
    # Scoped artifact links and accidental data URIs do not belong in model context.
    text = ARTIFACT.sub("[Generated image available to image tools]", text)
    text = VIDEO_ARTIFACT.sub("[Generated video available for soundtrack editing]", text)
    text = AUDIO_ARTIFACT.sub("[Generated audio available]", text)
    return re.sub(r"data:image/[^\s)]+", "[Image data omitted]", text)


def references(messages, turns=6):
    """Latest batch wins. Return only if the router explicitly requests an image."""
    relevant = [m for m in messages if m.get("role") in ("user", "assistant")][-turns * 2 :]
    for message in reversed(relevant):
        images = message_images(message) if message.get("role") == "user" else []
        if images:
            return images
        if message.get("role") == "assistant":
            content = message.get("content", "")
            if isinstance(content, list):
                content = "\n".join(
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            if isinstance(content, str):
                urls = list(
                    {
                        urlsplit(url).path: url for url in reversed(ARTIFACT.findall(content))
                    }.values()
                )
                if urls:
                    return urls
    return []


def video_reference(messages, turns=6):
    relevant = [m for m in messages if m.get("role") in ("user", "assistant")][-turns * 2 :]
    for message in reversed(relevant):
        if message.get("role") == "assistant" and isinstance(message.get("content"), str):
            urls = VIDEO_ARTIFACT.findall(html.unescape(message["content"]))
            if urls:
                return urls[0]
    return ""
