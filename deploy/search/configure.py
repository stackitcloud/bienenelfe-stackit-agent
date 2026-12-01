"""Render SearXNG settings into private runtime storage, preserving the existing key."""

from pathlib import Path
import os
import re
import secrets


def render(root: Path):
    template = (root / "deploy/search/settings.yml").read_text()
    target = root / ".secrets/search-settings.yml"
    previous = target if target.exists() else root / "searxng-settings.yml"
    if previous.exists():
        match = re.search(
            r"(?m)^\s*secret_key:\s*['\"]?([a-f0-9]{64})['\"]?\s*$", previous.read_text()
        )
        if not match:
            raise ValueError(
                "Existing search key is not in the managed format; review before migration"
            )
        key = match[1]
    else:
        key = secrets.token_hex(32)
    if template.count("replace-at-deploy") != 1:
        raise ValueError("Search template must contain exactly one secret placeholder")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        output.write(template.replace("replace-at-deploy", key))
    temporary.chmod(0o600)
    temporary.replace(target)


if __name__ == "__main__":
    render(Path(__file__).resolve().parents[2])
