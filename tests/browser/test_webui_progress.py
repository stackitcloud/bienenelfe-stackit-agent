import asyncio, json, urllib.request, time, os
from pathlib import Path
from playwright.async_api import async_playwright

A = json.loads((Path(__file__).resolve().parents[2] / ".local/webui-admin.json").read_text())
base = A["url"].rstrip("/")
req = urllib.request.Request(
    base + "/api/v1/auths/signin",
    headers={"Content-Type": "application/json"},
    data=json.dumps({"email": A["email"], "password": A["password"]}).encode(),
)
with urllib.request.urlopen(req) as r:
    token = json.load(r)["token"]
PROOF = Path(__file__).resolve().parents[2] / ".local/quality"
PROOF.mkdir(parents=True, exist_ok=True)


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
            headless=True,
            args=["--no-sandbox"],
        )
        context = await browser.new_context(viewport={"width": 1360, "height": 980})
        page = await context.new_page()
        await page.goto(base)
        await page.evaluate('(token)=>localStorage.setItem("token",token)', token)
        await page.goto(base + "/?models=STACKIT-Assistent")
        await page.wait_for_timeout(3000)
        observed = []
        start = time.monotonic()

        def frame(payload):
            if isinstance(payload, str) and '"type":"status"' in payload:
                try:
                    message = json.loads(payload[2:] if payload.startswith("42") else payload)
                    event = message[1].get("data", {}) if isinstance(message, list) else message
                    if event.get("type") == "status":
                        observed.append(
                            {"seconds": round(time.monotonic() - start, 2), **event["data"]}
                        )
                except (ValueError, TypeError, IndexError):
                    pass

        # Capture the existing connection too: listeners must be attached before reload.
        page.on("websocket", lambda ws: ws.on("framereceived", frame))
        await page.reload()
        await page.wait_for_timeout(2500)
        await page.locator("#chat-input").fill(
            "Erzeuge ein Terraform-Beispiel für eine VM in einem vorhandenen STACKIT-Projekt. Erkläre auch die Voraussetzungen."
        )
        start = time.monotonic()
        await page.locator("#chat-input").press("Enter")
        saved = False
        for i in range(160):
            await page.wait_for_timeout(500)
            body = await page.locator("body").inner_text()
            if not saved and (
                "I am writing the answer" in body
                or "I am reading the specialist" in body
                or "I am clarifying the task" in body
            ):
                await page.screenshot(
                    path=str(PROOF / "browser-progress.png"),
                    clip={"x": 270, "y": 80, "width": 1090, "height": 850},
                )
                saved = True
            if any(e.get("done") for e in observed):
                break
        print(
            json.dumps(
                {"visible_status_screenshot": saved, "status_events": observed, "url": page.url},
                ensure_ascii=False,
            )
        )
        (PROOF / "browser-progress.json").write_text(
            json.dumps(
                {"visible_status_screenshot": saved, "status_events": observed},
                ensure_ascii=False,
                indent=2,
            )
        )
        assert saved and observed and observed[0]["seconds"] < 3 and observed[-1].get("done"), (
            "Progress did not reach the real UI"
        )

        await browser.close()


asyncio.run(main())
