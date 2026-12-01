"""Exercise uploaded-image analysis, editing, animation and topic isolation in the UI.

Uses only a freshly created synthetic image and its own test chat. Credentials come
from the ignored deployment file; no production conversations are exported.
"""

import asyncio, json, os, re, time, urllib.request
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from playwright.async_api import async_playwright

ROOT = Path(os.environ.get("KOLIBRI_PROJECT", Path(__file__).resolve().parents[2]))
OUT = Path(os.environ.get("IMAGE_TEST_OUTPUT", "/tmp/kolibri-image-input-ui"))
OUT.mkdir(parents=True, exist_ok=True)


async def main():
    image = Image.new("RGB", (768, 512), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 48)
    draw.text((50, 35), "STACKIT TEST 42", fill="black", font=font)
    draw.ellipse((80, 150, 320, 390), fill="red")
    draw.rectangle((440, 160, 660, 380), fill="blue")
    fixture = OUT / "input.png"
    image.save(fixture)
    account = json.loads((ROOT / ".local/webui-admin.json").read_text())
    base = account["url"].rstrip("/")
    request = urllib.request.Request(
        base + "/api/v1/auths/signin",
        data=json.dumps({"email": account["email"], "password": account["password"]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as r:
        token = json.load(r)["token"]
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(viewport={"width": 1360, "height": 1000})
        await context.add_init_script(
            "if(location.origin==="
            + json.dumps(base)
            + '){localStorage.setItem("token",'
            + json.dumps(token)
            + ")}"
        )
        page = await context.new_page()
        statuses = []
        errors = []

        def received(payload):
            if not isinstance(payload, str) or not payload.startswith("42"):
                return
            try:
                event = json.loads(payload[2:])[1].get("data", {})
                if event.get("type") == "status":
                    status = event["data"]
                    statuses.append(status)
                    if status.get("stage") != "waiting":
                        print(
                            json.dumps(
                                {
                                    "stage": status.get("stage"),
                                    "description": status.get("description"),
                                }
                            ),
                            flush=True,
                        )
            except (ValueError, TypeError, IndexError, AttributeError):
                pass

        page.on("websocket", lambda ws: ws.on("framereceived", received))
        page.on(
            "response",
            lambda response: errors.append(response.status) if response.status >= 500 else None,
        )
        await page.goto(base + "/?models=STACKIT-Assistent")
        await page.locator("#chat-input").wait_for(timeout=30000)
        async with page.expect_response(
            lambda response: "/api/v1/files/" in response.url and response.request.method == "POST",
            timeout=30000,
        ) as uploaded:
            await page.locator("input[type=file]").first.set_input_files(str(fixture))
        assert (await uploaded.value).ok, "Image upload failed"
        await page.wait_for_timeout(1500)
        turns = [
            (
                "analysis",
                "Was siehst du auf diesem Bild? Lies auch den Text. Antworte auf Deutsch.",
            ),
            (
                "edit",
                "Ändere in diesem Bild nur den roten Kreis zu einem grünen Kreis. Behalte das blaue Quadrat und den Text bei.",
            ),
            (
                "video",
                "Mach aus dem gerade bearbeiteten Bild ein 3 Sekunden langes Video. Der grüne Kreis soll langsam nach oben schweben. Die Kamera bleibt fest.",
            ),
            ("general", "Neues Thema: Warum schwimmt Eis auf Wasser? Antworte kurz auf Deutsch."),
        ]
        for kind, prompt in turns:
            statuses.clear()
            start = time.monotonic()
            await page.locator("#chat-input").fill(prompt)
            await page.locator("#chat-input").press("Enter")
            for attempt in range(2400):
                if any(s.get("done") for s in statuses):
                    break
                await page.wait_for_timeout(500)
            else:
                raise TimeoutError(kind + " did not finish")
            await page.wait_for_timeout(1500)
            match = re.search(r"/c/([^/?]+)", page.url)
            assert match, "Expected a newly created test chat"
            r = await context.request.get(
                base + "/api/v1/chats/" + match[1], headers={"Authorization": "Bearer " + token}
            )
            data = await r.json()
            history = data["chat"]["history"]
            answer = history["messages"][history["currentId"]]["content"]
            (OUT / (kind + "-answer.txt")).write_text(answer)
            assert not any(
                term in answer.lower()
                for term in (
                    "could not be started",
                    "generation failed",
                    "upload an image",
                    "internal server error",
                    "exceeded its time budget",
                )
            ), answer[:500]
            details = {}
            if kind == "analysis":
                assert "42" in answer and "blau" in answer.lower() and "rot" in answer.lower(), (
                    answer
                )
            elif kind == "edit":
                el = page.locator('img[alt="Generated image"]').last
                await el.wait_for(timeout=30000)
                await page.wait_for_function(
                    'Array.from(document.images).some(i=>i.alt==="Generated image"&&i.complete&&i.naturalWidth>0)',
                    timeout=30000,
                )
                details = await el.evaluate(
                    "(i)=>({width:i.naturalWidth,height:i.naturalHeight,loaded:i.complete})"
                )
                response = await context.request.get(await el.get_attribute("src"))
                assert response.ok
                (OUT / "edited.png").write_bytes(await response.body())
                edited = Image.open(OUT / "edited.png").convert("RGB")
                pixels = list(edited.getdata())
                total = len(pixels)
                green = sum(g > r * 1.4 and g > b * 1.4 and g > 80 for r, g, b in pixels) / total
                blue = sum(b > r * 1.4 and b > g * 1.4 and b > 80 for r, g, b in pixels) / total
                red = sum(r > g * 1.4 and r > b * 1.4 and r > 80 for r, g, b in pixels) / total
                assert green > 0.05 and blue > 0.05 and red < 0.01, {
                    "green": green,
                    "blue": blue,
                    "red": red,
                }
            elif kind == "video":
                el = page.locator("video").last
                await el.wait_for(timeout=30000)
                await page.wait_for_function(
                    'document.querySelector("video")?.readyState>=1', timeout=30000
                )
                details = await el.evaluate(
                    "(v)=>({width:v.videoWidth,height:v.videoHeight,duration:v.duration,controls:v.controls,error:v.error?.message??null})"
                )
                assert details["width"] > 0 and details["controls"] and not details["error"], (
                    details
                )
                await el.evaluate("(v)=>{v.muted=true;return v.play()}")
                await page.wait_for_timeout(700)
                assert await el.evaluate("(v)=>v.currentTime>0")
                await el.evaluate("(v)=>{v.pause();v.currentTime=0}")
                await page.wait_for_timeout(300)
                await el.screenshot(path=str(OUT / "video.png"))
                video_url = await el.evaluate("(v)=>v.currentSrc")
                response = await context.request.get(video_url)
                assert response.ok
                (OUT / "video.mp4").write_bytes(await response.body())
            else:
                assert not any(s.get("stage") == "media" for s in statuses), (
                    "Unrelated question activated image tools"
                )
                assert "dichte" in answer.lower(), answer
            if kind != "general":
                assert any(s.get("stage") == "media" for s in statuses), "Missing progress"
            result = {
                "kind": kind,
                "seconds": round(time.monotonic() - start, 1),
                "rendering": details,
                "stages": list(dict.fromkeys(s.get("stage") for s in statuses)),
            }
            results.append(result)
            print(json.dumps(result), flush=True)
            (OUT / "results.json").write_text(json.dumps(results, indent=2))
        assert not errors, errors
        await browser.close()


asyncio.run(main())
