import asyncio

import httpx

from demarly.features.managed_agents.openrouter_catalog import OpenRouterCatalogue


def model(model_id, name, *, inputs=("text",), outputs=("text",), endpoints=None):
    return {
        "id": model_id,
        "name": name,
        "architecture": {"input_modalities": list(inputs), "output_modalities": list(outputs)},
        "endpoints": endpoints,
    }


async def test_catalogue_uses_account_preferences_and_includes_new_text_models():
    calls = 0

    async def serve(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        assert str(request.url) == "https://openrouter.ai/api/v1/models/user"
        assert request.headers["authorization"] == "Bearer test-inference-key"
        return httpx.Response(
            200,
            json={
                "data": [
                    model("openrouter/auto", "OpenRouter: Auto"),
                    model("vendor/new-model:free", "Vendor: New Model", inputs=("text", "image")),
                    model("openai/gpt-oss-20b", "OpenAI: gpt-oss-20b"),
                    model("vendor/new-model:free", "Duplicate"),
                    model("vendor/new-model:batch", "Batch"),
                    model("vendor/new-model\n", "Invalid"),
                    model("vendor/" + "m" * 201, "Too Long"),
                    model("vendor/embed", "Embed", outputs=("embeddings",)),
                    model("vendor/transcribe", "Transcribe", inputs=("audio",)),
                    model("vendor/image", "Image", outputs=("image",)),
                    model("vendor/respond", "Responses Only", endpoints=["/api/v1/responses"]),
                    model("vendor/chat", "Chat", endpoints=["/api/v1/chat/completions"]),
                ]
            },
        )

    directory = OpenRouterCatalogue(transport=httpx.MockTransport(serve))
    first, second = await asyncio.gather(directory.get("test-inference-key"), directory.get("test-inference-key"))
    assert calls == 1
    assert first == second and not first.unavailable
    assert list(first.models.items()) == [
        ("openai/gpt-oss-20b", "OpenAI: gpt-oss-20b"),
        ("openrouter/auto", "OpenRouter: Auto"),
        ("vendor/new-model:free", "Vendor: New Model"),
        ("vendor/chat", "Chat"),
    ]


async def test_catalogue_retries_transient_errors_but_not_with_expired_or_revoked_models():
    now = 0
    status = 200
    calls = 0

    def serve(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(status, json={"data": [model("vendor/text", "Text")]})

    directory = OpenRouterCatalogue(transport=httpx.MockTransport(serve), clock=lambda: now)
    assert (await directory.get("test-inference-key")).models == {"vendor/text": "Text"}
    status = 503
    now = 300
    assert (await directory.get("test-inference-key")).models == {"vendor/text": "Text"}
    await directory.get("test-inference-key")
    assert calls == 2

    now = 901
    assert (await directory.get("test-inference-key")).unavailable
    assert calls == 3
    now = 920
    status = 200
    assert (await directory.get("test-inference-key")).models == {"vendor/text": "Text"}

    now = 1230
    status = 401
    revoked = await directory.get("test-inference-key")
    assert revoked.unavailable and not revoked.models


async def test_catalogue_never_reuses_a_previous_key_snapshot():
    def serve(request):
        if request.headers["authorization"] == "Bearer first-inference-key":
            return httpx.Response(200, json={"data": [model("vendor/one", "One")]})
        return httpx.Response(429)

    directory = OpenRouterCatalogue(transport=httpx.MockTransport(serve))
    assert (await directory.get("first-inference-key")).models == {"vendor/one": "One"}
    limited = await directory.get("second-inference-key")
    assert limited.unavailable and not limited.models
    # Rotating back must discard the second account's retry delay too.
    assert (await directory.get("first-inference-key")).models == {"vendor/one": "One"}
