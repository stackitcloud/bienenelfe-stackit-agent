import asyncio, copy, json, httpx, os
import app


async def main():
    cat = app.flavor_catalog(4)
    assert cat["count"] > 0
    assert all(x["vcpus"] == 4 for x in cat["flavors"])
    assert any(x["flavor"] == "g1.3" for x in cat["flavors"])
    print("4-vCPU catalogue:", cat["count"], "flavors; JSON characters:", len(json.dumps(cat)))
    print("Flavors:", [(x["flavor"], x["ram_gib"]) for x in cat["flavors"]])
    args = {
        "messages": [
            {"role": "system", "content": "Use tool results as reference."},
            {"role": "user", "content": "Welche flavor mot 4 cpu gibt es bei stackit?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "test_call",
                        "type": "function",
                        "function": {
                            "name": "read_public_source",
                            "arguments": '{"url":"https://docs.stackit.cloud/"}',
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "test_call",
                "content": "public source excerpt and evidence. " * 5000,
            },
        ],
        "model": "bienenelfe-1.1",
        "max_tokens": 2400,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "read_public_source",
                    "parameters": {"type": "object", "properties": {"url": {"type": "string"}}},
                },
            }
        ],
    }
    async with httpx.AsyncClient(timeout=90) as c:
        count = await app.fit_context(args, c)
        assert count <= 16384 - 2400 - 256
        assert args["messages"][-1]["tool_call_id"] == "test_call"
        assert args["messages"][-2]["tool_calls"][0]["id"] == "test_call"
        print("Oversized tool result safely fitted:", count, "tokens; tool pairing preserved")
        old = {
            "model": "bienenelfe-1.1",
            "max_tokens": 2400,
            "messages": [
                {"role": "user", "content": "Old conversation. " * 8000},
                {"role": "assistant", "content": "old answer"},
                {"role": "user", "content": "Current question"},
            ],
        }
        count = await app.fit_context(old, c)
        assert old["messages"][-1]["content"] == "Current question"
        print("Long history fitted:", count, "tokens")
        body = {
            "model": "STACKIT-Assistent",
            "messages": [
                {"role": "user", "content": "Welche flavor mot 4 cpu gibt es bei stackit?"}
            ],
            "stream": False,
            "max_tokens": 1800,
        }
        r = await c.post(
            "http://localhost:8090/v1/chat/completions",
            json=body,
            headers={"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]},
        )
        r.raise_for_status()
        answer = r.json()["choices"][0]["message"]["content"]
        assert answer and "g1.3" in answer
        print("Exact user question HTTP", r.status_code, answer[:7000])


asyncio.run(main())
