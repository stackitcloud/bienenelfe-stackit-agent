"""Generate public test media through the real authenticated chat and check rendering."""

import asyncio, json, os, re, time, urllib.request, sys
from pathlib import Path
from playwright.async_api import async_playwright

ROOT = Path(os.environ.get("KOLIBRI_PROJECT", str(Path(__file__).resolve().parents[2])))
OUT = Path(os.environ.get("MEDIA_TEST_OUTPUT", "/tmp/kolibri-media-ui"))
OUT.mkdir(parents=True, exist_ok=True)
a = json.loads((ROOT / ".local/webui-admin.json").read_text())
base = a["url"].rstrip("/")
r = urllib.request.Request(
    base + "/api/v1/auths/signin",
    data=json.dumps({"email": a["email"], "password": a["password"]}).encode(),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(r, timeout=30) as response:
    token = json.load(response)["token"]


async def main():
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
            headless=True,
            args=["--no-sandbox"],
        )
        context = await browser.new_context(viewport={"width": 1360, "height": 1000})
        await context.add_init_script(
            "if(location.origin==="
            + json.dumps(base)
            + '){localStorage.setItem("token",'
            + json.dumps(token)
            + ")}"
        )
        for kind, prompt in [
            (
                "image",
                "Erzeuge ein Bild im Querformat: Ein kleiner Kolibri schwebt vor einer blauen Blume, fotorealistisch.",
            ),
            (
                "video",
                "Erstelle ein 3 Sekunden langes Video im Querformat: Ein roter Papierflieger gleitet langsam durch einen hellen Raum, feste Kamera.",
            ),
        ]:
            if "--video-only" in sys.argv and kind != "video":
                continue
            page = await context.new_page()
            status = []

            def received(payload):
                if not isinstance(payload, str) or not payload.startswith("42"):
                    return
                try:
                    event = json.loads(payload[2:])[1].get("data", {})
                    if event.get("type") == "status":
                        status.append(event["data"])
                        if event["data"].get("stage") != "waiting":
                            print(
                                json.dumps(
                                    {
                                        "kind": kind,
                                        "stage": event["data"].get("stage"),
                                        "description": event["data"].get("description"),
                                    }
                                ),
                                flush=True,
                            )
                except (ValueError, TypeError, IndexError, AttributeError):
                    pass

            page.on("websocket", lambda ws: ws.on("framereceived", received))
            await page.goto(base + "/?models=STACKIT-Assistent")
            await page.locator("#chat-input").wait_for(timeout=30000)
            start = time.monotonic()
            await page.locator("#chat-input").fill(prompt)
            await page.locator("#chat-input").press("Enter")
            selector = 'img[alt="Generated image"]' if kind == "image" else "video"
            for attempt in range(2500):
                if await page.locator(selector).count():
                    break
                if any(x.get("done") for x in status):
                    await page.wait_for_timeout(2000)
                    if not await page.locator(selector).count():
                        match = re.search(r"/c/([^/?]+)", page.url)
                        if match:
                            r = await context.request.get(
                                base + "/api/v1/chats/" + match.group(1),
                                headers={"Authorization": "Bearer " + token},
                            )
                            data = await r.json()
                            history = data["chat"]["history"]
                            # Only the freshly created public test chat; redact scoped media links.
                            text = "\n".join(
                                v.get("content", "")
                                for v in history["messages"].values()
                                if v.get("role") == "assistant"
                            )
                            print(
                                json.dumps(
                                    {
                                        "kind": kind,
                                        "own_test_answer": re.sub(
                                            r"https?://[^\s)<>]+", "[URL]", text
                                        ),
                                    }
                                ),
                                flush=True,
                            )
                        raise AssertionError("Completed chat has no media element: " + kind)
                await page.wait_for_timeout(500)
            else:
                raise TimeoutError("Media response did not complete")
            if kind == "image":
                await page.wait_for_function(
                    'Array.from(document.images).some(i=>i.alt==="Generated image" && i.complete && i.naturalWidth>0)',
                    timeout=30000,
                )
                details = await page.locator(selector).first.evaluate(
                    "(i)=>({width:i.naturalWidth,height:i.naturalHeight,loaded:i.complete})"
                )
            else:
                await page.wait_for_function(
                    'document.querySelector("video")?.readyState>=1', timeout=30000
                )
                details = await page.locator(selector).first.evaluate(
                    "(v)=>({width:v.videoWidth,height:v.videoHeight,duration:v.duration,controls:v.controls,error:v.error?.message??null})"
                )
                assert details["width"] > 0 and details["controls"] and not details["error"], (
                    details
                )
                await page.locator(selector).first.evaluate("(v)=>{v.muted=true;return v.play()}")
                await page.wait_for_timeout(700)
                assert await page.locator(selector).first.evaluate("(v)=>v.currentTime>0")
            assert any(s.get("stage") == "media" for s in status), status
            assert (
                await page.get_by_role(
                    "link",
                    name="Download image" if kind == "image" else "Download video",
                    exact=True,
                ).count()
                > 0
            )
            result = {
                "kind": kind,
                "seconds": round(time.monotonic() - start, 1),
                "rendering": details,
                "status_stages": [s.get("stage") for s in status],
                "chat_path": re.sub(r"^https?://[^/]+", "", page.url),
            }
            results.append(result)
            (OUT / (kind + "-result.json")).write_text(
                json.dumps(result, ensure_ascii=False, indent=2)
            )
            print(json.dumps(result, ensure_ascii=False), flush=True)
            await page.locator(selector).first.scroll_into_view_if_needed()
            await page.locator(selector).first.screenshot(path=str(OUT / (kind + ".png")))
            await page.close()
        await browser.close()
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))


asyncio.run(main())
