"""Replay a private failing history in a separate UI chat and verify an image edit.

Operator-only: creates a private test chat and one GPU job. The fixture is a JSON
array of role/content messages ending in the user request to retry. Keep it and
the output outside Git. The source conversation is never modified.
"""

import asyncio
import json
import os
from pathlib import Path
import time
import uuid

from playwright.async_api import async_playwright


async def main():
    os.umask(0o077)
    root = Path(__file__).resolve().parents[2]
    auth = json.loads((root / ".local/webui-admin.json").read_text())
    base = auth["url"].rstrip("/")
    history = json.loads(Path(os.environ["MEDIA_TEST_HISTORY"]).read_text())
    assert history[-1]["role"] == "user" and history[-2]["role"] == "assistant"
    output = Path(os.environ["MEDIA_TEST_OUTPUT"])
    output.mkdir(parents=True, exist_ok=True)
    messages = {}
    previous = None
    for item in history[:-1]:
        assert item["role"] in ("user", "assistant") and isinstance(item["content"], str)
        ident = str(uuid.uuid4())
        messages[ident] = {
            **item,
            "id": ident,
            "parentId": previous,
            "childrenIds": [],
            "timestamp": int(time.time()),
            "done": True,
            "model": "STACKIT-Assistent",
            "models": ["STACKIT-Assistent"],
        }
        if previous:
            messages[previous]["childrenIds"] = [ident]
        previous = ident
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
            headless=True,
            args=["--no-sandbox"],
        )
        context = await browser.new_context()
        signed_in = await context.request.post(
            base + "/api/v1/auths/signin",
            data={"email": auth["email"], "password": auth["password"]},
        )
        assert signed_in.ok
        token = (await signed_in.json())["token"]
        created = await context.request.post(
            base + "/api/v1/chats/new",
            headers={"Authorization": "Bearer " + token},
            data={
                "chat": {
                    "title": "Media follow-up regression",
                    "models": ["STACKIT-Assistent"],
                    "history": {"messages": messages, "currentId": previous},
                    "messages": list(messages.values()),
                    "params": {},
                }
            },
        )
        assert created.ok, created.status
        chat_id = (await created.json())["id"]
        await context.add_init_script(
            "if(location.origin==="
            + json.dumps(base)
            + '){localStorage.setItem("token",'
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
                    statuses.append(event["data"])
                    if event["data"].get("stage") != "waiting":
                        print(event["data"].get("stage"), flush=True)
            except (ValueError, TypeError, IndexError, AttributeError):
                pass

        page.on("websocket", lambda ws: ws.on("framereceived", received))
        await page.goto(base + "/c/" + chat_id)
        await page.locator("#chat-input").wait_for(timeout=30000)
        selector = 'img[alt="Generated image"]'
        await page.locator(selector).last.wait_for(timeout=30000)
        original_urls = await page.locator(selector).evaluate_all("images=>images.map(i=>i.src)")
        original_url = await page.locator(selector).last.evaluate("i=>i.src")
        assert original_url.startswith(base + "/media/jobs/")
        original = await context.request.get(original_url)
        assert original.ok
        (output / "original.png").write_bytes(await original.body())
        statuses.clear()
        await page.locator("#chat-input").fill(history[-1]["content"])
        await page.locator("#chat-input").press("Enter")

        async def new_image_index():
            urls = await page.locator(selector).evaluate_all("images=>images.map(i=>i.src)")
            return next((i for i, url in enumerate(urls) if url not in original_urls), None)

        # Older messages can leave the rendered window as a new reply arrives.
        # Detect a new artifact URL rather than an increase in DOM image count.
        for _ in range(2400):
            index = await new_image_index()
            if index is not None:
                break
            if any(s.get("done") for s in statuses):
                await page.wait_for_timeout(2000)
                index = await new_image_index()
                assert index is not None, "Retry returned no new image"
                break
            await page.wait_for_timeout(500)
        else:
            raise TimeoutError("Image follow-up did not complete")
        edited = page.locator(selector).nth(index)
        for _ in range(60):
            if await edited.evaluate("i=>i.complete && i.naturalWidth>0"):
                break
            await page.wait_for_timeout(500)
        else:
            raise AssertionError("Edited preview did not load")
        url = await edited.evaluate("i=>i.src")
        assert url.startswith(base + "/media/jobs/") and url != original_url
        result = await context.request.get(url.replace("/result.png?", "/status?"))
        assert result.ok
        job = await result.json()
        assert job["status"] == "completed" and job["result"]["input_count"] == 1
        if os.environ.get("MEDIA_TEST_REQUIRE_PLAN"):
            assert job.get("plan_url")
            plan_response = await context.request.get(job["plan_url"])
            assert plan_response.ok
            plan = await plan_response.json()
            assert plan["sha256"] == job["result"]["plan_sha256"]
            assert plan["plan"]["scope"] == "patch"
            assert plan["plan"]["representation"] == "diagram"
            assert job["result"]["plan_usage"] == "sidecar"
            assert job["result"]["prompt_upsampler"]
            if review := job["result"].get("review"):
                assert review["status"] in ("pass", "fail", "uncertain")
                assert len(job["result"]["attempts"]) <= 2
            if review and review["status"] != "pass":
                assert await page.get_by_text(
                    "The image was generated, but its visual check", exact=False
                ).count()
            assert await page.get_by_role(
                "link", name="Download image plan (JSON)", exact=True
            ).count()
            (output / "plan.json").write_text(json.dumps(plan, indent=2))
        assert any(s.get("stage") == "media" for s in statuses)
        result = await context.request.get(url)
        assert result.ok
        (output / "edited.png").write_bytes(await result.body())
        (output / "result.json").write_text(json.dumps({"chat_id": chat_id, "job": job}))
        print("PASS: original history including refusals produced an edited image in the UI")
        await browser.close()


asyncio.run(main())
