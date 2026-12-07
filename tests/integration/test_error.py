import asyncio, json, os
import httpx, app


async def main():
    real = httpx.AsyncClient

    def respond(request):
        if request.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "test"})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1]})
        return httpx.Response(400, json={"error": {"message": "request exceeds context size"}})

    app.httpx.AsyncClient = lambda **kw: real(transport=httpx.MockTransport(respond), **kw)
    try:
        r = await app.completion(
            {"model": "Bienenelfe-1.1", "messages": [{"role": "user", "content": "test"}]},
            "Bearer " + os.environ["SERVICE_TOKEN"],
        )
        assert r.status_code == 400
        assert r.headers["content-type"] == "application/json"
        assert json.loads(r.body)["error"]["code"] == "upstream_request_rejected"
        print("Upstream 400 preserved as structured JSON 400; no Internal Server Error: OK")
    finally:
        app.httpx.AsyncClient = real


asyncio.run(main())
