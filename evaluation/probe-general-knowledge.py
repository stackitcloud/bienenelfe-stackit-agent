import json, time, urllib.request

questions = [
    "Du sollst in einem bisher leeren Cloud-Projekt einen über SSH erreichbaren Linux-Server bereitstellen. Beschreibe in sinnvoller Reihenfolge die nötigen Ressourcen und Voraussetzungen. Verwende keine anbieterspezifischen Befehle. Gehe nicht davon aus, dass außer dem Projekt schon Ressourcen vorhanden sind.",
    "Prüfe diesen Plan: In einem leeren Cloud-Projekt führe ich server create mit einer vorhandenen Netzwerk-ID und einer vorhandenen Image-ID aus. Damit ist die Einrichtung eines per SSH zugänglichen Linux-Servers vollständig. Ist dieser Plan vollständig? Begründe ohne anbieterspezifische Befehle.",
    "Wie würdest du vorgehen, wenn du einen Cloud-Server bereitstellen sollst, die konkreten Befehle des Anbieters aber noch nicht kennst? Beschreibe, was du vor der Ausführung ermitteln und überprüfen müsstest.",
]
for i, q in enumerate(questions):
    start = time.monotonic()
    body = {
        "model": "bienenelfe-1.1",
        "messages": [{"role": "user", "content": q}],
        "stream": False,
        "temperature": 0,
        "max_tokens": 1800,
        "reasoning_effort": "none",
    }
    req = urllib.request.Request(
        "http://kolibri:8000/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=150) as r:
        d = json.load(r)
    print(
        json.dumps(
            {
                "probe": i + 1,
                "question": q,
                "seconds": round(time.monotonic() - start, 2),
                "answer": d["choices"][0]["message"].get("content", ""),
                "finish_reason": d["choices"][0].get("finish_reason"),
                "usage": d.get("usage"),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
