> All hostnames in the examples are placeholders; use the actual hostname from the private deployment configuration.

# Programmatic Access to the Kolibri Assistant

Status: November 29, 2026. The public endpoint was successfully tested with a login token and `stream: false`. The response contained `model: STACKIT-Assistent`, the response text, and `research_trace`.

## Endpoint and Model Profile

| Setting | Value |
|---|---|
| URL | `https://kolibri.example.com/api/chat/completions` |
| Method | `POST` |
| Format | OpenAI-compatible chat completions request and response |
| Model ID | `STACKIT-Assistent` |
| Authentication | `Authorization: Bearer <TOKEN>` |
| Content Type | `Content-Type: application/json` |

With `model: STACKIT-Assistent`, the customized flow is executed: general answers, demand-dependent tool selection, PIM, repository and web research, as well as Terraform checks if applicable. The API client does not need to call these tools itself. Details: [Demand-dependent tools](architecture.md).

`Kolibri-1.1` refers to the direct model profile without this automatic extension. The local model server on port 8000 is also not the entry point for the customized assistant. Public access occurs via HTTPS and the user login of Open WebUI.

## Authentication

### Already usable: Login Token

Log in with an existing WebUI user account:

```http
POST /api/v1/auths/signin
Content-Type: application/json

{
  "email": "DEINE-E-MAIL-ADRESSE",
  "password": "DEIN-PASSWORT"
}
```

The field `token` of the JSON response is then passed as a Bearer token. The credentials are those of the personal WebUI account, not the STACKIT service account file. A login token is a session token; re-login is necessary upon expiration. The Python example below keeps password and token only in memory and does not output them.

### For regular integrations: personal API keys

During the test on November 29, 2026, `ENABLE_API_KEYS` was set to `false`. The API key function was not activated by the documentation; the already tested login uses a login token.

The following steps are provided in Open WebUI for API keys:

1. As an administrator under **Settings → Authentication → API Keys**, activate the function and save.
2. If necessary, grant non-administrators the **API Keys** permission via a suitable user group.
3. In the respective user account under **Settings → Account → API keys / Secrets**, create a key.
4. Use this key instead of the login token in the Bearer header.

An API key takes over the permissions of the associated account. If API key endpoint restrictions are activated, the used path `/api/chat/completions` must be released. Operation and permissions are described in the [Open WebUI API keys documentation](https://docs.openwebui.com/features/authentication-access/api-keys/).

## Single Request with curl

`KOLIBRI_TOKEN` must be filled beforehand with a valid login token or a personal API key to be activated in the future.

```bash
curl --fail-with-body --max-time 210 \
  https://kolibri.example.com/api/chat/completions \
  -H "Authorization: Bearer $KOLIBRI_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "STACKIT-Assistent",
    "stream": false,
    "messages": [
      {
        "role": "user",
        "content": "Welche STACKIT-Flavors haben 4 vCPUs?"
      }
    ]
  }'
```

The response text is under `choices[0].message.content`. The additional field `research_trace` contains diagnostic data such as selected plugins, sources, and call counts. It belongs to our extension, not to the general OpenAI format.

## Python: Login and Follow-up Question

The example uses only the Python standard library. It queries its own credentials interactively and sends the actual previous conversation history with the follow-up question.

```python
import getpass
import json
import urllib.request

BASE_URL = "https://kolibri.example.com"


def post(path, payload, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=210) as response:
        return json.load(response)


login = post("/api/v1/auths/signin", {
    "email": input("WebUI-E-Mail: "),
    "password": getpass.getpass("WebUI-Passwort: "),
})
token = login["token"]
del login
messages = []


def ask(question):
    messages.append({"role": "user", "content": question})
    result = post("/api/chat/completions", {
        "model": "STACKIT-Assistent",
        "stream": False,
        "messages": messages,
    }, token)
    answer = result["choices"][0]["message"]["content"]
    messages.append({"role": "assistant", "content": answer})
    return answer


print(ask("What is DNS?"))
print(ask("Please explain this with a simple example."))
```

For a new independent chat, empty `messages`. Without a sent history, the assistant cannot reliably resolve references like "that". No WebUI chat ID is required for this call style.

## Response Behavior and Limits

- The examples use the tested variant `stream: false`: An HTTP request delivers the complete answer after processing. The browser's progress notifications do not appear as intermediate responses in this mode.
- The backend flow currently has a processing budget of 180 seconds. The examples give the HTTP client 210 seconds; a higher client limit may be useful during queues. A single inference slot means that simultaneous requests may wait.
- HTTP errors should be handled by the client. Additionally, a technical or internal error message may be in the response text; `research_trace.error` may be set upon backend aborts. HTTP 200 alone is therefore not proof of quality.
- For the customized profile, the relevant response and research parameters come from `assistant/`. Additional OpenAI request fields are not automatically supported configuration overrides.
- The adjustments are the same flow as in the chat, not additionally trained model weights. The known technical limitations also apply to API access.

The general interface reference is in the [Open WebUI API documentation](https://docs.openwebui.com/reference/api-endpoints/). For this installation, `/api/chat/completions` was specifically checked; this guide requires no additional public `/v1` proxy.

## Media Requests

Via the same chat endpoint and model ID `STACKIT-Assistent`, image and video requests are possible, e.g., "Generate an image of a hummingbird" or "Create a three-second video of a paper airplane". Use streaming and a client timeout of at least 1,200 seconds. Status messages contain real generation steps. The final chat response contains Markdown images or a multi-line `<video>` block with URL plus download links; API clients must render this themselves. Links are signed read permissions for exactly one request, valid for 30 days by default. A separate public Images/Videos API is not provided. Details and storage locations: [MEDIA.md](media.md).

## Language and model compatibility

The visible profile name is **STACKIT Assistant**. Keep using `STACKIT-Assistent` as the API model ID; it remains stable for existing clients and chats. Instructions and fixed progress messages use English. Generated answers follow the language of the current request or an explicitly requested language.

### Image inputs

The extended profile accepts OpenAI-style multimodal messages at the same endpoint:

```python
import base64
from pathlib import Path

image = base64.b64encode(Path("screenshot.png").read_bytes()).decode()
messages = [{"role": "user", "content": [
    {"type": "text", "text": "Explain this screenshot and read its visible text."},
    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image}}
]}]
# Pass messages with model="STACKIT-Assistent" through the authenticated chat API.
```

For edits, ask for the change in the text part; for image-to-video, describe the desired movement. Use PNG, JPEG or WebP data URIs. Arbitrary HTTP URLs and filesystem paths are rejected. Signed images previously generated by this application can be reused from assistant history; the media service verifies the signature and reads the local artifact without network access. Keep prior user/assistant messages for follow-ups or attach the image again. Do not send image input to the direct `Kolibri-1.1` profile.

Image analysis returns ordinary answer text. Edits and videos return the same signed artifacts described above. Uploaded images are limited to 10 MiB and 20 megapixels each, two images per operation, one for video. The UI normalizes its authenticated uploads to this data-URI format before calling the assistant. The model router receives only text and attachment markers; image bytes go to the selected local image model.

For spoken recordings, music and videos with sound, describe the complete desired result in the chat request. The assistant runs the required components automatically and returns an audio/video player and download link. Use streaming and a long client timeout; see [audio and soundtracks](audio.md) for examples and limits.
