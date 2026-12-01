"""Replay catalog scenarios in the real WebUI; capture only our own test chats."""

import asyncio, json, os, re, time, urllib.request
from pathlib import Path
import yaml
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
import sys

sys.path.insert(0, str(ROOT / "evaluation"))
from scenarios import check_turn

CATALOG = yaml.safe_load((ROOT / "evaluation/cases.yaml").read_text())
CASES = [
    c
    for c in CATALOG["cases"]
    if c["id"] in ("conversation-lza-to-cli-vm", "cli-vm-empty-project-fresh")
]
if "--routing-smoke" in sys.argv:
    for case in yaml.safe_load((ROOT / "evaluation/routing-cases.yaml").read_text())["cases"]:
        if case["id"] in ("general-dns", "pim-to-general"):
            CASES.append(
                {
                    "id": case["id"],
                    "messages": [{"role": "user", "content": t["question"]} for t in case["turns"]],
                }
            )
A = json.loads((ROOT / ".local/webui-admin.json").read_text())
BASE = A["url"].rstrip("/")


def api(path, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(
        BASE + path, headers=headers, data=json.dumps(data).encode() if data is not None else None
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


TOKEN = api("/api/v1/auths/signin", {"email": A["email"], "password": A["password"]})["token"]


async def main():
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"),
            headless=True,
            args=["--no-sandbox"],
        )
        context = await browser.new_context(viewport={"width": 1360, "height": 980})
        await context.add_init_script(
            "if(location.origin==="
            + json.dumps(BASE)
            + '){localStorage.setItem("token",'
            + json.dumps(TOKEN)
            + ")}"
        )
        for case in CASES:
            page = await context.new_page()
            status = []
            requests = []

            def received(payload):
                if not isinstance(payload, str) or not payload.startswith("42"):
                    return
                try:
                    event = json.loads(payload[2:])[1].get("data", {})
                    if event.get("type") == "status":
                        status.append(event["data"])
                except (ValueError, TypeError, IndexError, AttributeError):
                    pass

            def sent(request):
                if request.method == "POST" and re.search(
                    r"/api/chat/completions/?(?:\?|$)", request.url
                ):
                    try:
                        body = request.post_data_json
                        messages = list(body.get("messages", []))
                        user = body.get("user_message")
                        if not messages and isinstance(user, dict):
                            messages = [{"role": "user", "content": user.get("content", "")}]
                        elif not messages and isinstance(user, str):
                            messages = [{"role": "user", "content": user}]

                        def content(m):
                            value = m.get("content", "")
                            return (
                                value
                                if isinstance(value, str)
                                else "\n".join(
                                    x.get("text", "")
                                    for x in value
                                    if isinstance(x, dict) and x.get("type") == "text"
                                )
                            )

                        requests.append(
                            {
                                "model": body.get("model"),
                                "user_messages": [
                                    content(m) for m in messages if m.get("role") == "user"
                                ],
                                "history_transport": "explicit_messages"
                                if body.get("messages") is not None
                                else "server_reconstructed",
                                "parent_message_id": body.get("parent_id")
                                if isinstance(body.get("parent_id"), str)
                                else None,
                                "previous_assistant_messages": sum(
                                    m.get("role") == "assistant" for m in messages
                                ),
                                "payload_keys": sorted(body),
                                "request_ids": {
                                    key: body.get(key)
                                    for key in ("id", "message_id", "parent_id", "chat_id")
                                    if isinstance(body.get(key), str)
                                    and re.fullmatch(r"[0-9a-f-]{36}", body[key])
                                },
                            }
                        )
                    except (ValueError, TypeError):
                        pass

            page.on("websocket", lambda ws: ws.on("framereceived", received))
            page.on("request", sent)
            await page.goto(BASE + "/?models=STACKIT-Assistent")
            await page.locator("#chat-input").wait_for(timeout=30000)
            turns = []
            previous_assistant_id = None
            previous_chat_id = None
            for index, message in enumerate(case["messages"]):
                offset = len(status)
                count = len(requests)
                started = time.monotonic()
                await page.locator("#chat-input").fill(message["content"])
                await page.locator("#chat-input").press("Enter")
                for i in range(390):
                    await page.wait_for_timeout(500)
                    if any(s.get("done") for s in status[offset:]):
                        break
                else:
                    raise TimeoutError("No final UI status for " + case["id"])
                await page.wait_for_timeout(1500)
                match = re.search(r"/c/([^/?]+)", page.url)
                if not match:
                    raise AssertionError("UI did not persist a chat")
                chat = await asyncio.to_thread(api, "/api/v1/chats/" + match.group(1), None, TOKEN)
                history = chat["chat"]["history"]
                current = history["currentId"]
                stored = history["messages"][current]
                # Some versions leave currentId on the user until their final persistence update.
                if stored.get("role") != "assistant":
                    children = [
                        m
                        for m in history["messages"].values()
                        if m.get("role") == "assistant" and m.get("parentId") == current
                    ]
                    if not children:
                        raise AssertionError("No persisted assistant message")
                    stored = children[-1]
                request = next(
                    (
                        r
                        for r in requests[count:]
                        if r["user_messages"]
                        and " ".join(message["content"].split())
                        in " ".join(r["user_messages"][-1].split())
                    ),
                    None,
                )
                if request is None:
                    print(
                        json.dumps(
                            {
                                "case": case["id"],
                                "turn": index + 1,
                                "captured_requests": requests[count:],
                                "expected": message["content"],
                                "stored_role": stored.get("role"),
                                "stored_parent": stored.get("parentId"),
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
                    raise AssertionError("UI request capture did not match the latest question")
                # Export public test text and narrow request diagnostics; never auth headers or all chats.
                previous = turns[-1]["answer"] if turns else None
                body_diagnostics = check_turn(case, index, stored.get("content", ""), {}, previous)
                turns.append(
                    {
                        "body_diagnostics": body_diagnostics,
                        "turn": index + 1,
                        "seconds": round(time.monotonic() - started, 2),
                        "request": request,
                        "answer": stored.get("content", ""),
                        "status_stages": [s.get("stage") for s in status[offset:]],
                        "persisted_done": stored.get("done"),
                        "same_chat_as_previous": None
                        if index == 0
                        else match.group(1) == previous_chat_id,
                        "parent_link_matches_previous": None
                        if index == 0
                        else request.get("parent_message_id") == previous_assistant_id,
                    }
                )
                previous_assistant_id = stored.get("id") or current
                previous_chat_id = match.group(1)
                print(
                    json.dumps(
                        {
                            "id": case["id"],
                            "turn": index + 1,
                            "seconds": turns[-1]["seconds"],
                            "correct_latest_user_request": True,
                            "answer_chars": len(turns[-1]["answer"]),
                        }
                    ),
                    flush=True,
                )
            results.append({"id": case["id"], "turns": turns})
            await page.close()
        await browser.close()
    dest = ROOT / "evaluation/results" / ("webui-scenarios-" + str(int(time.time())) + ".json")
    dest.write_text(
        json.dumps(
            {"scope": "Only freshly created public evaluation chats", "results": results},
            ensure_ascii=False,
            indent=2,
        )
    )
    print("Saved:", dest, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
