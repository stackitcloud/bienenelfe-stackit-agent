import asyncio, json, copy
import httpx
from context_budget import fit_context, MEMORY_PREFIX, memory_evidence

Q = "Erzeuge mir ein terraform Beispiel, welches ausgehend von einem leeren STACKIT Projekt eine vm erstellt. Variable sollen eben die Projekt id, cpu, ram, disksize, disk performance und os sein."


async def main():
    messages = [
        {
            "role": "system",
            "content": "Policy: preserve the current user request. QUELLEN:\n"
            + "Reference source. " * 3000,
        },
        {"role": "user", "content": Q},
    ]
    for i in range(70):
        ident = "call_" + str(i)
        messages.extend(
            [
                {
                    "role": "assistant",
                    "content": None,
                    "reasoning_content": "Intermediate internal reasoning. " * 100,
                    "tool_calls": [
                        {
                            "id": ident,
                            "type": "function",
                            "function": {
                                "name": "read_repository_file",
                                "arguments": json.dumps(
                                    {
                                        "repository": "terraform",
                                        "path": f"docs/resources/resource{i}.md",
                                    }
                                ),
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": ident,
                    "content": json.dumps(
                        {
                            "url": f"https://github.com/stackitcloud/terraform-provider-stackit/blob/abc/docs/resource{i}.md",
                            "path": f"docs/resource{i}.md",
                            "revision": "abc",
                            "content": (
                                "project_id boot_volume performance_class machine_type image_id\n"
                                * 110
                            ),
                        }
                    ),
                },
            ]
        )
    body = {"messages": messages, "max_tokens": 3200, "model": "bienenelfe-1.1"}
    async with httpx.AsyncClient(timeout=120) as c:
        count = await fit_context(body, c)
        assert count <= 16384 - 3200 - 256
        assert [x["content"] for x in body["messages"] if x["role"] == "user"] == [Q]
        calls = {t["id"] for m in body["messages"] for t in m.get("tool_calls", [])}
        replies = {m["tool_call_id"] for m in body["messages"] if m["role"] == "tool"}
        assert calls == replies
        assert memory_evidence(body["messages"])
        assert all("reasoning_content" not in m for m in body["messages"])
        print(
            "70 large tool cycles fit:",
            count,
            "tokens; latest question and tool pairs preserved; source memory retained",
            flush=True,
        )
        candidate = "```hcl\n" + ('variable "project_id" { type = string }\n' * 80) + "```"
        task = {
            "latest_question": Q,
            "candidate_answer": candidate,
            "sources": [
                {"url": f"https://example.com/{i}", "text": "source text " * 1500}
                for i in range(35)
            ],
        }
        review = {
            "messages": [
                {
                    "role": "system",
                    "content": "Review source evidence without changing the candidate.",
                },
                {"role": "user", "content": json.dumps(task)},
            ],
            "max_tokens": 3200,
        }
        count = await fit_context(review, c)
        out = json.loads(review["messages"][1]["content"])
        assert out["candidate_answer"] == candidate and out["latest_question"] == Q
        print(
            "Large review evidence fitted without changing question or candidate code:",
            count,
            flush=True,
        )


asyncio.run(main())
