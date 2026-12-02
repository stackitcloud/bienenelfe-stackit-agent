"""Check repository links and deployment paths without credentials or network access."""

from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit
import yaml

ROOT = Path(__file__).resolve().parents[1]


def main():
    errors = []
    directories = [
        "docs",
        "assistant",
        "services",
        "scripts",
        "tests",
        "evaluation",
        "examples",
        "infra",
        "deploy",
    ]
    documents = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "SECURITY.md"]
    for directory in directories:
        documents.extend(
            p
            for p in (ROOT / directory).rglob("*.md")
            if not any(part.startswith(".") for part in p.relative_to(ROOT).parts)
        )
    for document in documents:
        # Fenced examples may intentionally contain illustrative Markdown links.
        text = re.sub(r"```.*?```", "", document.read_text(), flags=re.S)
        for link in re.findall(r'\[[^\]]*\]\(([^\s)]+)(?:\s+"[^"]*")?\)', text):
            target = urlsplit(link.strip("<>"))
            if target.scheme or not target.path:
                continue
            path = (document.parent / unquote(target.path)).resolve()
            if not path.is_relative_to(ROOT) or not path.exists():
                errors.append(f"{document.relative_to(ROOT)}: missing local link {link}")
    for compose_file in (ROOT / "compose.yaml", ROOT / "deploy/media/compose.yaml"):
        compose = yaml.safe_load(compose_file.read_text())
        for name, service in compose["services"].items():
            context = service.get("build")
            dockerfile = "Dockerfile"
            if isinstance(context, dict):
                dockerfile = context.get("dockerfile", dockerfile)
                context = context["context"]
            if context and not (compose_file.parent / context / dockerfile).is_file():
                errors.append(f"{name}: missing Docker build context {context}/{dockerfile}")
            for volume in service.get("volumes", []):
                if isinstance(volume, str):
                    source = volume.split(":", 1)[0]
                    if (
                        source.startswith("./")
                        and not source.startswith("./.secrets")
                        and not (compose_file.parent / source).exists()
                    ):
                        errors.append(f"{name}: missing source mount {source}")
    cloud_init = ROOT / "infra/compute/../../scripts/install.sh"
    if not cloud_init.is_file():
        errors.append("Compute module cloud-init source is missing")
    for script in sorted((ROOT / "scripts").glob("*.sh")):
        result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        if result.returncode:
            errors.append(f"{script.relative_to(ROOT)}: {result.stderr.strip()}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(
        f"Repository checks passed: {len(documents)} Markdown files, Compose paths and shell syntax."
    )


if __name__ == "__main__":
    main()
