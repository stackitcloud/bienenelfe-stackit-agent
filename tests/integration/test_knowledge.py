import os, json, urllib.request, urllib.parse

T = os.environ["SERVICE_TOKEN"]


def call(path):
    r = urllib.request.urlopen(
        urllib.request.Request(
            "http://localhost:8090" + path, headers={"Authorization": "Bearer " + T}
        ),
        timeout=80,
    )
    return json.load(r)


print(json.dumps(call("/status"), ensure_ascii=False, indent=2))
for source, q in [
    ("terraform", "stackit_server"),
    ("cli", "authentication"),
    ("sdk-go", "authentication"),
    ("sdk-python", "client"),
    ("sdk-java", "client"),
    ("docs", "server"),
    ("framework", "contributor setup"),
    ("website", "AGB Leistungsschein"),
    ("landing-zone", "configurator"),
    ("pim", "n2.28d.g2"),
]:
    r = call("/search?" + urllib.parse.urlencode({"q": q, "source": source}))
    assert r, source + " has no search results"
    print(source, r[0]["title"], r[0]["url"])
r = call("/pim/skus?q=n2.28d.g2&language=en")
assert r
print("Exact SKU:", r[0]["id"])
print(
    "Web search:",
    json.dumps(call("/web/search?q=STACKIT+Cloud+Framework"), ensure_ascii=False)[:3000],
)
for url in ["http://127.0.0.1", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"]:
    try:
        call("/fetch?" + urllib.parse.urlencode({"url": url}))
        raise AssertionError("Private URL allowed")
    except urllib.error.HTTPError as e:
        assert e.code == 400
print("Private destinations blocked: OK")
