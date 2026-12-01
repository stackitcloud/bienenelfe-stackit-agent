"""Real-model routing regressions. Only public test prompts/results are persisted."""

import json, os, time, sys
from pathlib import Path
import httpx, yaml

cases = yaml.safe_load(Path(sys.argv[1]).read_text())["cases"]
selected = set(sys.argv[3:])
dest = Path(sys.argv[2])
with httpx.Client(timeout=210) as client, dest.open("w") as output:
    for case in cases:
        if selected and case["id"] not in selected:
            continue
        messages = []
        for index, turn in enumerate(case["turns"]):
            messages.append({"role": "user", "content": turn["question"]})
            start = time.monotonic()
            r = client.post(
                "http://localhost:8090/v1/chat/completions",
                headers={"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]},
                json={"model": "STACKIT-Assistent", "messages": messages, "stream": False},
            )
            r.raise_for_status()
            data = r.json()
            answer = data["choices"][0]["message"]["content"]
            trace = data.get("research_trace", {})
            route = trace.get("route", {})
            checks = {
                "no_error": not trace.get("error"),
                "task": route.get("task") == turn["task"],
                "sources": set(turn["sources"]) <= set(trace.get("selected_sources", [])),
                "format": not turn.get("format") or route.get("format") == turn["format"],
                "plugins": set(turn.get("plugins", [])) <= set(trace.get("plugins", [])),
            }
            if turn["task"] == "general":
                checks["zero_tools"] = not trace.get("plugins") and all(
                    trace.get("counts", {}).get(k) == 0
                    for k in (
                        "index_searches",
                        "repository_reads",
                        "repository_searches",
                        "web_searches",
                        "validation_calls",
                        "pim_lookups",
                    )
                )
            if turn["task"] == "terraform":
                checks["validated"] = trace.get("counts", {}).get("validation_calls", 0) > 0
            if turn.get("format") == "cli":
                checks["no_terraform"] = (
                    "terraform" not in trace.get("plugins", [])
                    and "```hcl" not in answer
                    and trace.get("counts", {}).get("validation_calls") == 0
                )
            if case["id"] == "general-web":
                checks["no_stackit_sources"] = not trace.get("selected_sources")
                checks["web_executed"] = trace.get("counts", {}).get("web_searches", 0) > 0
            row = {
                "id": case["id"],
                "turn": index + 1,
                "question": turn["question"],
                "answer": answer,
                "trace": trace,
                "seconds": round(time.monotonic() - start, 2),
                "checks": checks,
            }
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            print(
                json.dumps(
                    {k: row[k] for k in ("id", "turn", "seconds", "checks")}, ensure_ascii=False
                ),
                flush=True,
            )
            messages.append({"role": "assistant", "content": answer})
