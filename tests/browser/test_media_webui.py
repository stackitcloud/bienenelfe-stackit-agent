"""Generate public test media through the real authenticated chat and check rendering."""

import asyncio, json, os, re, time, urllib.request, sys
from pathlib import Path
from playwright.async_api import async_playwright

os.umask(0o077)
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


async def image_followup(page, context, status):
    """Edit a generated reference after discussion, without uploading it again."""
    selector = 'img[alt="Generated image"]'
    count = await page.locator(selector).count()
    status.clear()
    await page.locator("#chat-input").fill("Erkläre allgemein, warum Vögel Nektar trinken.")
    await page.locator("#chat-input").press("Enter")
    for _ in range(240):
        if any(s.get("done") for s in status):
            break
        await page.wait_for_timeout(500)
    else:
        raise TimeoutError("Intervening explanation did not complete")
    assert not any(s.get("stage") == "media" for s in status), status
    await page.wait_for_timeout(1000)
    assert await page.locator(selector).count() == count
    status.clear()
    await page.locator("#chat-input").fill(
        "Ändere nur die Blume zu rot. Erhalte den Bienenelfe, Hintergrund, Bildaufbau und die Beleuchtung."
    )
    await page.locator("#chat-input").press("Enter")
    edited = page.locator(selector).nth(count)
    await edited.wait_for(timeout=1200000)
    for _ in range(60):
        if await edited.evaluate("i=>i.complete && i.naturalWidth>0"):
            break
        await page.wait_for_timeout(500)
    else:
        raise AssertionError("Edited image did not load")
    assert any(s.get("stage") == "media" for s in status), status
    url = await edited.evaluate("i=>i.src")
    original = await page.locator(selector).first.evaluate("i=>i.src")
    assert url.startswith(base + "/media/jobs/") and url != original
    response = await context.request.get(url.replace("/result.png?", "/status?"))
    assert response.ok
    job = await response.json()
    assert job["status"] == "completed" and job["result"]["input_count"] == 1
    response = await context.request.get(url)
    assert response.ok
    (OUT / "image-followup.png").write_bytes(await response.body())
    (OUT / "image-followup-job.json").write_text(json.dumps(job))
    print(
        "PASS: same-chat image edit after explanation, reference reused and preview loaded",
        flush=True,
    )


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
        cases = [
            (
                "image",
                "Erzeuge ein Bild im Querformat: Ein kleiner Bienenelfe schwebt vor einer blauen Blume, fotorealistisch.",
            ),
            (
                "video",
                "Erstelle ein 3 Sekunden langes Video im Querformat: Ein roter Papierflieger gleitet langsam durch einen hellen Raum, feste Kamera.",
            ),
        ]
        if "--images" in sys.argv:
            cases = [
                cases[0],
                (
                    "image_edit",
                    "Ändere im angehängten Bild nur die blaue Blume zu rot. Erhalte den Bienenelfe, Hintergrund, Bildaufbau und die Beleuchtung.",
                ),
            ]
        if "--image-followup" in sys.argv:
            cases = [cases[0]]
        if "--audio" in sys.argv:
            cases = [
                (
                    "speech",
                    'Erzeuge eine deutsche Audiodatei. Sprich exakt: "Willkommen bei unserem gemeinsamen Test."',
                ),
                ("music", "Erzeuge zwölf Sekunden ruhige instrumentale Klaviermusik ohne Gesang."),
                (
                    "video_audio",
                    'Erzeuge ein 3 Sekunden langes Video im Querformat: Ein Segelboot auf ruhigem Wasser. Mit leiser Klaviermusik und deutscher Sprecherstimme: "Willkommen an Bord."',
                ),
            ]
        if "--sequence" in sys.argv:
            cases = [
                (
                    "video_sequence",
                    "Mache aus dem angehängten Bild einen 12-sekündigen Film im Querformat. Das Segelboot soll sich sanft auf dem Wasser bewegen. Mit weichen Übergängen und ruhiger Klaviermusik, ohne Sprecherstimme. Entscheide selbst, wie du den Film aufbaust.",
                )
            ]
        for kind, prompt in cases:
            if "--video-only" in sys.argv and not kind.startswith("video"):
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
            if kind in ("video_sequence", "image_edit"):
                fixture = (
                    OUT / "image-result.png"
                    if kind == "image_edit"
                    else Path(os.environ["MEDIA_TEST_IMAGE"])
                )
                async with page.expect_response(
                    lambda response: (
                        "/api/v1/files/" in response.url and response.request.method == "POST"
                    ),
                    timeout=30000,
                ) as uploaded:
                    await page.locator("input[type=file]").first.set_input_files(str(fixture))
                assert (await uploaded.value).ok
                await page.wait_for_timeout(1500)
            start = time.monotonic()
            await page.locator("#chat-input").fill(prompt)
            await page.locator("#chat-input").press("Enter")
            selector = (
                'img[alt="Generated image"]'
                if kind.startswith("image")
                else 'audio[src*="/media/jobs/"]'
                if kind in ("speech", "music")
                else "video"
            )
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
            if kind.startswith("image"):
                await page.wait_for_function(
                    'Array.from(document.images).some(i=>i.alt==="Generated image" && i.complete && i.naturalWidth>0)',
                    timeout=30000,
                )
                details = await page.locator(selector).first.evaluate(
                    "(i)=>({width:i.naturalWidth,height:i.naturalHeight,loaded:i.complete})"
                )
            else:
                await page.wait_for_function(
                    "(selector)=>document.querySelector(selector)?.readyState>=1",
                    arg=selector,
                    timeout=30000,
                )
                details = await page.locator(selector).first.evaluate(
                    "(v)=>({width:v.videoWidth,height:v.videoHeight,duration:v.duration,controls:v.controls,error:v.error?.message??null})"
                )
                assert details["duration"] > 0 and details["controls"] and not details["error"], (
                    details
                )
                await page.locator(selector).first.evaluate("(v)=>{v.muted=true;return v.play()}")
                await page.wait_for_timeout(700)
                assert await page.locator(selector).first.evaluate("(v)=>v.currentTime>0")
            assert any(s.get("stage") == "media" for s in status), status
            assert (
                await page.get_by_role(
                    "link",
                    name="Download image"
                    if kind.startswith("image")
                    else "Download audio"
                    if kind in ("speech", "music")
                    else "Download video",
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
            if kind.startswith("image"):
                url = await page.locator(selector).first.evaluate("i=>i.src")
                assert url.startswith(base + "/media/jobs/")
                response = await context.request.get(url)
                assert response.ok
                (OUT / (kind + "-result.png")).write_bytes(await response.body())
                response = await context.request.get(url.replace("/result.png?", "/status?"))
                assert response.ok
                job = await response.json()
                (OUT / (kind + "-job.json")).write_text(json.dumps(job))
                assert job["result"]["input_count"] == int(kind == "image_edit")
                if expected := os.environ.get("MEDIA_TEST_EXPECTED_IMAGE_MODEL"):
                    assert job["result"]["model"] == expected
                result["model"] = job["result"]["model"]
            else:
                url = await page.locator(selector).first.evaluate("v=>v.src")
                assert url.startswith(base + "/media/jobs/")
                extension = "wav" if kind in ("speech", "music") else "mp4"
                response = await context.request.get(url)
                assert response.ok
                (OUT / (kind + "." + extension)).write_bytes(await response.body())
                status_url = url.replace("/result." + extension + "?", "/status?")
                response = await context.request.get(status_url)
                job = await response.json()
                (OUT / (kind + "-job.json")).write_text(json.dumps(job))
                if kind == "music":
                    assert abs(details["duration"] - 12) < 0.02
                if kind == "video_sequence":
                    assert job["result"]["sequence"] and job["result"]["scene_count"] == 2
                    assert job["result"]["transition"] == "fade"
                    assert job["result"]["has_audio"] and set(job["result"]["audio"]) == {"music"}
                    assert abs(details["duration"] - 12) < 0.1
                    assert details["width"] > details["height"]
                    label = "Part" if job["result"]["continuity"] == "continue" else "Scene"
                    assert any(f"{label} 1 of 2" in item.get("description", "") for item in status)
                    assert any(f"{label} 2 of 2" in item.get("description", "") for item in status)
                if kind == "video_audio":
                    assert job["result"]["has_audio"] and set(job["result"]["audio"]) == {
                        "speech",
                        "music",
                    }
                    assert abs(details["duration"] - 3) < 0.1
            results.append(result)
            (OUT / (kind + "-result.json")).write_text(
                json.dumps(result, ensure_ascii=False, indent=2)
            )
            print(json.dumps(result, ensure_ascii=False), flush=True)
            await page.locator(selector).first.scroll_into_view_if_needed()
            await page.locator(selector).first.screenshot(path=str(OUT / (kind + ".png")))
            if kind == "video_audio":
                import hashlib
                import subprocess
                import imageio_ffmpeg

                def video_hash(path):
                    data = subprocess.check_output(
                        [
                            imageio_ffmpeg.get_ffmpeg_exe(),
                            "-v",
                            "error",
                            "-i",
                            str(path),
                            "-map",
                            "0:v:0",
                            "-c:v",
                            "copy",
                            "-f",
                            "h264",
                            "-",
                        ]
                    )
                    return hashlib.sha256(data).hexdigest()

                count = await page.locator("video").count()
                status.clear()
                await page.locator("#chat-input").fill(
                    "Unterlege dieses Video mit ruhiger Gitarrenmusik. Keine Sprecherstimme. Die Bilder sollen unverändert bleiben."
                )
                await page.locator("#chat-input").press("Enter")
                for _ in range(2400):
                    if await page.locator("video").count() > count:
                        break
                    if any(item.get("done") for item in status):
                        await page.wait_for_timeout(2000)
                        assert await page.locator("video").count() > count, (
                            "Soundtrack follow-up returned no video"
                        )
                        break
                    await page.wait_for_timeout(500)
                else:
                    raise TimeoutError("Soundtrack follow-up exceeded deadline")
                await page.wait_for_function(
                    'Array.from(document.querySelectorAll("video")).at(-1)?.readyState>=1',
                    timeout=30000,
                )
                player = page.locator("video").last
                await player.evaluate("v=>{v.muted=true;return v.play()}")
                await page.wait_for_timeout(700)
                assert await player.evaluate("v=>v.currentTime>0 && !v.error")
                url = await player.evaluate("v=>v.src")
                assert url.startswith(base + "/media/jobs/")
                response = await context.request.get(url)
                assert response.ok
                target = OUT / "video-followup.mp4"
                target.write_bytes(await response.body())
                assert video_hash(target) == video_hash(OUT / "video_audio.mp4")
                response = await context.request.get(url.replace("/result.mp4?", "/status?"))
                followup = await response.json()
                assert set(followup["result"]["audio"]) == {"music"}
                (OUT / "video-followup-job.json").write_text(json.dumps(followup))
                print(
                    "PASS: soundtrack follow-up, audio playback and unchanged video bitstream",
                    flush=True,
                )
            if kind == "image" and "--image-followup" in sys.argv:
                await image_followup(page, context, status)
            await page.close()
        await browser.close()
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))


asyncio.run(main())
