"""Exercise a real browser upload and native-profile file-context handoff.

Operator-only: pass a document explicitly. Private inputs and generated answers
stay under .local, never in the repository. No production chats are inspected.
"""

import argparse
import asyncio
import json
import re
from pathlib import Path
import time
import urllib.request

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]


async def run(args):
    out = ROOT / ".local/document-check" / str(int(time.time()))
    out.mkdir(parents=True, mode=0o700)
    account = json.loads((ROOT / ".local/webui-admin.json").read_text())
    base = account["url"].rstrip("/")
    request = urllib.request.Request(
        base + "/api/v1/auths/signin",
        data=json.dumps({"email": account["email"], "password": account["password"]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        token = json.load(response)["token"]
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context()
        await context.add_init_script(
            "if(location.origin==="
            + json.dumps(base)
            + "){localStorage.setItem('token',"
            + json.dumps(token)
            + ")}"
        )
        page = await context.new_page()
        statuses = []

        def received(payload):
            if not isinstance(payload, str) or not payload.startswith("42"):
                return
            try:
                event = json.loads(payload[2:])[1].get("data", {})
                if event.get("type") == "status":
                    status = event["data"]
                    statuses.append(status)
                    if status.get("stage") != "waiting":
                        print("Progress:", status.get("stage") or status.get("action"), flush=True)
            except (ValueError, KeyError, TypeError, IndexError):
                pass

        page.on("websocket", lambda ws: ws.on("framereceived", received))
        await page.goto(base + "/?models=STACKIT-Assistent")
        await page.locator("#chat-input").wait_for(timeout=60000)
        async with page.expect_response(
            lambda response: "/api/v1/files/" in response.url and response.request.method == "POST",
            timeout=60000,
        ) as uploaded:
            await page.locator("input[type=file]").first.set_input_files(str(args.document))
        upload = await uploaded.value
        assert upload.ok, "Upload failed"
        file = await upload.json()
        headers = {"Authorization": "Bearer " + token}
        for _ in range(120):
            response = await context.request.get(
                base + "/api/v1/files/" + file["id"], headers=headers
            )
            data = await response.json()
            state = data.get("data", {}).get("status")
            if state == "completed":
                break
            if state == "failed":
                raise AssertionError("Document extraction failed")
            await page.wait_for_timeout(1000)
        else:
            raise TimeoutError("Document extraction did not complete")
        extracted = data.get("data", {}).get("content", "")
        (out / "extracted.txt").write_text(extracted)
        assert extracted.strip(), "Extraction produced no text"
        print("Extracted characters:", len(extracted), flush=True)
        for turn, prompt in enumerate([args.prompt] + ([args.followup] if args.followup else [])):
            statuses.clear()
            await page.locator("#chat-input").fill(prompt)
            await page.locator("#chat-input").press("Enter")
            for _ in range(900):
                if any(s.get("stage") in ("completed", "draft", "failed") for s in statuses):
                    break
                await page.wait_for_timeout(500)
            else:
                await page.screenshot(path=str(out / "timeout.png"))
                raise TimeoutError("Chat did not finish")
            await page.wait_for_timeout(2000)
            chat_id = page.url.split("/c/")[-1].split("?")[0]
            response = await context.request.get(base + "/api/v1/chats/" + chat_id, headers=headers)
            chat = await response.json()
            (out / f"chat-{turn}.json").write_text(json.dumps(chat, ensure_ascii=False))
            history = chat["chat"]["history"]
            answer = history["messages"][history["currentId"]].get("content", "")
            (out / f"answer-{turn}.txt").write_text(answer)
            assert answer.strip(), "No visible answer"
            if turn == 0:
                for expected in args.expect:
                    observed = re.sub(r"(?<=\d)[,. \u00a0\u202f](?=\d{3}(?:\D|$))", "", answer)
                    assert expected.casefold() in observed.casefold(), (
                        "Missing expected document evidence: " + expected
                    )
            print(
                "Completed turn:",
                turn,
                "chat:",
                chat_id,
                "answer characters:",
                len(answer),
                flush=True,
            )
        await browser.close()
    print("Private test outputs:", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--followup")
    parser.add_argument("--expect", action="append", default=[])
    asyncio.run(run(parser.parse_args()))
