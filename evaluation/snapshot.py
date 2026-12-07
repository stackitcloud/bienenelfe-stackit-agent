#!/usr/bin/env python3
"""Capture explicit public reference documents; never reads the production DB."""

import argparse, hashlib, json, time, urllib.request
from pathlib import Path
from urllib.parse import urlparse
import yaml
from bs4 import BeautifulSoup

ALLOWED = {"api.github.com", "raw.githubusercontent.com", "framework.stackit.cloud"}


def fetch(url):
    if urlparse(url).scheme != "https" or urlparse(url).hostname not in ALLOWED:
        raise ValueError("Reference host is not allowlisted")

    # The selected services do not need redirects; reject instead of following
    # an unverified Location header to another destination.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    req = urllib.request.Request(url, headers={"User-Agent": "STACKIT-Bienenelfe-Evaluation/1.0"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=30) as response:
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Reference exceeds download budget")
        return raw.decode()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True)
    args = p.parse_args()
    docs = []
    for source, repo in [
        ("cli", "stackit-cli"),
        ("sdk-go", "stackit-sdk-go"),
        ("sdk-python", "stackit-sdk-python"),
        ("sdk-java", "stackit-sdk-java"),
    ]:
        commit = json.loads(
            fetch("https://api.github.com/repos/stackitcloud/" + repo + "/commits/HEAD")
        )["sha"]
        info = json.loads(
            fetch("https://api.github.com/repos/stackitcloud/" + repo + "/readme?ref=" + commit)
        )
        text = fetch(
            "https://raw.githubusercontent.com/stackitcloud/"
            + repo
            + "/"
            + commit
            + "/"
            + info["path"]
        )
        docs.append(
            {
                "id": source + "-readme",
                "url": "https://github.com/stackitcloud/"
                + repo
                + "/blob/"
                + commit
                + "/"
                + info["path"],
                "revision": commit,
                "text": text,
            }
        )
    for ident, path in [
        ("coriolis", "cloudbase/cloudbase-coriolis"),
        ("coriolis-installer", "stackit/coriolis-stackit-installer"),
    ]:
        url = "https://framework.stackit.cloud/de/migration/assetcontainer/" + path + "/"
        soup = BeautifulSoup(fetch(url), "html.parser")
        main = soup.find("main") or soup
        for element in main.select("script,style,nav,header,footer,aside"):
            element.decompose()
        docs.append(
            {
                "id": ident,
                "url": url,
                "revision": "published-page-snapshot",
                "text": main.get_text("\n", strip=True),
            }
        )
    for d in docs:
        d.update(sha256=hashlib.sha256(d["text"].encode()).hexdigest(), captured_at=time.time())
    with Path(args.output).open("x") as file:
        json.dump({"schema_version": 1, "documents": docs}, file, ensure_ascii=False, indent=2)
    print("Captured", len(docs), "public documents; no production database access")


if __name__ == "__main__":
    main()
