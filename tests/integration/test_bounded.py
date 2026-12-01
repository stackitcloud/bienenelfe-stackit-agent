import httpx, json, time, re, os
from pathlib import Path

base = "http://127.0.0.1:8090"
questions = [
    "Erzeuge mir ein terraform Beispiel, welches ausgehend von einem leeren STACKIT Projekt eine vm erstellt. Variable sollen eben die Projekt id, cpu, ram, disksize, disk performance und os sein.",
    "Und nun ein kubernetes beispiel, inklusive anbindung an das stackit dns",
    "Ergänze das Beispiel um eine zweite Worker-Gruppe mit Autoscaling.",
]
messages = []
failures = []
for i, q in enumerate(questions):
    messages.append({"role": "user", "content": q})
    start = time.monotonic()
    response = httpx.post(
        base + "/v1/chat/completions",
        headers={"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]},
        json={"model": "STACKIT-Assistent", "messages": messages, "stream": False},
        timeout=200,
    )
    response.raise_for_status()
    data = response.json()
    text = data["choices"][0]["message"]["content"]
    trace = data.get("research_trace", {})
    Path("/data/bounded-test-" + str(i) + ".json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2)
    )
    print(
        json.dumps(
            {
                "turn": i,
                "seconds": round(time.monotonic() - start, 1),
                "plan": trace.get("plan"),
                "counts": trace.get("counts"),
                "validation": trace.get("validation"),
                "answer_start": text[:180],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    if i in (1, 2):
        if not ("stackit_ske_cluster" in text and "stackit_dns_zone" in text):
            failures.append((i, "Missing Kubernetes/DNS"))
        if 'resource "stackit_server"' in text:
            failures.append((i, "Old VM task leaked into current task"))
        if not re.search(r"dns\s*=\s*\{[^}]*enabled\s*=\s*true", text, re.S):
            failures.append((i, "Missing native DNS integration"))
    if not (trace.get("validation") or {}).get("valid"):
        failures.append((i, "Generated HCL failed validation"))
    if (trace.get("validation") or {}).get("warning_count", 0):
        failures.append((i, "Provider warnings remain"))
    if trace.get("counts", {}).get("generation_calls", 999) > 2:
        failures.append((i, "Missing or exceeded generation budget"))
    if trace.get("counts", {}).get("repository_reads", 0) > 10:
        failures.append((i, "Repository read budget exceeded"))
    messages.append({"role": "assistant", "content": text})
assert not failures, failures
print(
    "PASS: three generated follow-up answers validated without warnings, Kubernetes/DNS preserved.",
    flush=True,
)
