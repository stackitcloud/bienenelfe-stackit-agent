import httpx, os, json, re

Q = "Erzeuge mir ein terraform Beispiel, welches ausgehend von einem leeren STACKIT Projekt eine vm erstellt. Variable sollen eben die Projekt id, cpu, ram, disksize, disk performance und os sein."
r = httpx.post(
    "http://localhost:8090/v1/chat/completions",
    headers={"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]},
    json={
        "model": "STACKIT-Assistent",
        "messages": [{"role": "user", "content": Q}],
        "max_tokens": 4000,
        "stream": False,
    },
    timeout=300,
)
r.raise_for_status()
d = r.json()
text = d["choices"][0]["message"]["content"]
print("REVIEW", d.get("grounding_review"), flush=True)
print("ANSWER", text, flush=True)
assert "```" in text and "stackit_server" in text
assert "Kontextbudget" not in text
open("/tmp/terraform-answer.txt", "w").write(text)
