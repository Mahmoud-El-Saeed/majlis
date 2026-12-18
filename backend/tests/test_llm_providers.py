"""Ticket 01 + ADR-0020: provider adapters over maintained libraries.

The seam is still the provider client (`ProviderOp` in, classified
`ProviderResult` out); underneath, Groq/OpenRouter chat go through
LangChain, Whisper through the native Groq SDK, and Gemini embeddings
through the native google-genai SDK. Transports are mocked at the httpx
layer the SDKs inject, so no network is touched and a diagnostic can never
carry the decrypted key into the usage log.
"""

from typing import cast

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel

from app.core.llm.providers import (
    ExperientialLabsClient,
    GeminiClient,
    GroqClient,
    OpenRouterClient,
    ProviderFailure,
    ProviderOp,
    ProviderPayloadTooLarge,
    ProviderSegment,
    UnsupportedOperation,
    build_provider_clients,
    redact,
)
from app.models.llm_key import LlmCallOutcome


def _json_response(data: object, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status, json=data, request=httpx.Request("POST", "https://provider.test")
    )


def _chat_completion(content: str = "pong", tool_calls: list | None = None) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
        message["content"] = None
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "m",
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }


class _Segments(BaseModel):
    segments: list[str]


async def test_groq_chat_sends_model_and_bearer_key_and_reads_tokens() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response(_chat_completion())

    client = GroqClient(transport=httpx.MockTransport(handler))
    result = await client.call(
        ProviderOp(kind="chat", model="openai/gpt-oss-20b", text="ping"),
        "gsk_secret1234",
    )

    assert str(seen[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer gsk_secret1234"
    assert b"openai/gpt-oss-20b" in seen[0].content
    assert result.text == "pong"
    assert result.tokens_in == 7
    assert result.tokens_out == 3


async def test_groq_structured_output_is_pydantic_validated_with_tokens() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        import json

        return _json_response(
            _chat_completion(
                tool_calls=[
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "_Segments",
                            "arguments": json.dumps(
                                {"segments": ["أ", "ب"]}, ensure_ascii=False
                            ),
                        },
                    }
                ]
            )
        )

    client = GroqClient(transport=httpx.MockTransport(handler))
    result = await client.call(
        ProviderOp(kind="chat", model="openai/gpt-oss-20b", text="ping", schema=_Segments),
        "gsk_secret1234",
    )

    assert isinstance(result.structured, _Segments)
    assert result.structured.segments == ["أ", "ب"]
    assert result.tokens_in == 7
    assert result.tokens_out == 3


async def test_chat_adapter_closes_groq_provider_client() -> None:
    from langchain_core.messages import AIMessage

    class _SdkClient:
        def __init__(self) -> None:
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    class _AsyncCompletions:
        def __init__(self) -> None:
            self._client = _SdkClient()

    class _Model:
        def __init__(self) -> None:
            self.async_client = _AsyncCompletions()
            self.sdk = self.async_client._client

        async def ainvoke(self, text: str) -> AIMessage:
            return AIMessage(content="pong")

    model = _Model()
    client = GroqClient(chat_factory=lambda op, key: cast(BaseChatModel, model))  # type: ignore[arg-type]

    await client.call(
        ProviderOp(kind="chat", model="openai/gpt-oss-20b", text="ping"),
        "gsk_secret1234",
    )

    assert model.sdk.closed is True


async def test_chat_adapter_closes_openrouter_provider_client() -> None:
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage

    class _SdkClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    class _Model:
        def __init__(self) -> None:
            self.sdk = _SdkClient()
            self.client = SimpleNamespace(
                sdk_configuration=SimpleNamespace(async_client=self.sdk, client=None)
            )

        async def ainvoke(self, text: str) -> AIMessage:
            return AIMessage(content="pong")

    model = _Model()
    client = OpenRouterClient(chat_factory=lambda op, key: cast(BaseChatModel, model))  # type: ignore[arg-type]

    await client.call(
        ProviderOp(kind="chat", model="some/model", text="ping"), "sk-or-secret"
    )

    assert model.sdk.closed is True


async def test_openrouter_adapter_reads_usage_from_fake_chat_model() -> None:
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage

    fake = GenericFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="مرحبا",
                    usage_metadata={
                        "input_tokens": 5,
                        "output_tokens": 2,
                        "total_tokens": 7,
                    },
                )
            ]
        )
    )
    client = OpenRouterClient(chat_factory=lambda op, key: fake)

    result = await client.call(
        ProviderOp(kind="chat", model="some/model", text="ping"), "sk-or-secret"
    )

    assert result.text == "مرحبا"
    assert result.tokens_in == 5
    assert result.tokens_out == 2


async def test_experientiallabs_chat_uses_configured_base_url_and_bearer_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response(_chat_completion("مرحبا"))

    client = ExperientialLabsClient(
        base_url="https://api.experientiallabs.ai/v1",
        transport=httpx.MockTransport(handler),
    )
    result = await client.call(
        ProviderOp(kind="chat", model="gpt-6-luna", text="ping"),
        "xpl_secret1234",
    )

    assert str(seen[0].url) == "https://api.experientiallabs.ai/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer xpl_secret1234"
    assert b"gpt-6-luna" in seen[0].content
    assert result.text == "مرحبا"
    assert result.tokens_in == 7
    assert result.tokens_out == 3


async def test_build_provider_clients_includes_experientiallabs() -> None:
    clients = build_provider_clients()
    assert set(clients) == {"groq", "openrouter", "gemini", "experientiallabs"}
    assert isinstance(clients["experientiallabs"], ExperientialLabsClient)


async def test_gemini_embed_uses_header_not_query_and_returns_vector() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response({"embeddings": [{"values": [0.1, 0.2, 0.3]}]})

    client = GeminiClient(transport=httpx.MockTransport(handler))
    result = await client.call(
        ProviderOp(
            kind="embed",
            model="gemini-embedding-001",
            text="ping",
            dimensions=3,
            task_type="RETRIEVAL_QUERY",
        ),
        "gemini_secret1234",
    )

    assert "gemini_secret1234" not in str(seen[0].url)
    assert seen[0].headers["x-goog-api-key"] == "gemini_secret1234"
    assert "gemini-embedding-001" in str(seen[0].url)
    assert b'"outputDimensionality": 3' in seen[0].content
    assert result.embedding == (0.1, 0.2, 0.3)
    assert result.tokens_in is None
    assert result.tokens_out is None


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (429, LlmCallOutcome.rate_limited),
        (503, LlmCallOutcome.provider_error),
        (401, LlmCallOutcome.client_error),
    ],
)
async def test_provider_http_status_is_classified(status: int, outcome) -> None:
    client = GroqClient(
        transport=httpx.MockTransport(
            lambda r: _json_response({"error": "gsk_secret1234 rejected"}, status)
        )
    )

    with pytest.raises(ProviderFailure) as exc:
        await client.call(
            ProviderOp(kind="chat", model="m", text="ping"), "gsk_secret1234"
        )

    assert exc.value.outcome == outcome
    assert "gsk_secret1234" not in exc.value.diagnostic


async def test_connection_failure_is_network_and_diagnostic_is_redacted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "connect failed for gsk_secret1234 with gsk%5Fsecret1234", request=request
        )

    client = GroqClient(transport=httpx.MockTransport(handler))

    with pytest.raises(ProviderFailure) as exc:
        await client.call(
            ProviderOp(kind="chat", model="m", text="ping"), "gsk_secret1234"
        )

    assert exc.value.outcome == LlmCallOutcome.network_error
    assert "gsk_secret1234" not in exc.value.diagnostic
    assert "gsk%5Fsecret1234" not in exc.value.diagnostic


async def test_groq_transcribe_posts_multipart_and_parses_verbose_segments(
    tmp_path,
) -> None:
    audio = tmp_path / "chunk.mp3"
    audio.write_bytes(b"ID3 audio bytes")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response(
            {
                "text": "نص",
                "duration": 12.5,
                "segments": [
                    {"start": 0.0, "end": 1.5, "text": " أول "},
                    {"start": 2, "end": 3.25, "text": "ثاني"},
                ],
            }
        )

    client = GroqClient(transport=httpx.MockTransport(handler))
    result = await client.call(
        ProviderOp(
            kind="transcribe",
            model="whisper-large-v3",
            audio_path=str(audio),
            language="ar",
            timeout_sec=900,
        ),
        "gsk_secret1234",
    )

    request = seen[0]
    assert str(request.url) == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert request.headers["authorization"] == "Bearer gsk_secret1234"
    body = request.content
    assert b'name="model"' in body and b"whisper-large-v3" in body
    assert b'name="response_format"' in body and b"verbose_json" in body
    assert b'name="language"' in body and b"\r\n\r\nar\r\n" in body
    assert b"ID3 audio bytes" in body
    assert result.duration == 12.5
    assert result.segments == (
        ProviderSegment(start=0.0, end=1.5, text="أول"),
        ProviderSegment(start=2.0, end=3.25, text="ثاني"),
    )


async def test_payload_too_large_is_distinct_from_a_bad_key(tmp_path) -> None:
    audio = tmp_path / "chunk.mp3"
    audio.write_bytes(b"x")
    client = GroqClient(
        transport=httpx.MockTransport(
            lambda r: _json_response({"error": "gsk_secret1234 too large"}, 413)
        )
    )
    with pytest.raises(ProviderPayloadTooLarge) as exc:
        await client.call(
            ProviderOp(kind="transcribe", model="m", audio_path=str(audio)),
            "gsk_secret1234",
        )
    assert exc.value.outcome == LlmCallOutcome.client_error
    assert "gsk_secret1234" not in exc.value.diagnostic


async def test_unsupported_operation_is_not_a_key_failure() -> None:
    gemini = GeminiClient(transport=httpx.MockTransport(lambda r: _json_response({})))
    with pytest.raises(UnsupportedOperation):
        await gemini.call(
            ProviderOp(kind="chat", model="m", text="ping"), "gemini_secret1234"
        )

    groq = GroqClient(transport=httpx.MockTransport(lambda r: _json_response({})))
    with pytest.raises(UnsupportedOperation):
        await groq.call(
            ProviderOp(kind="embed", model="m", text="ping"), "gsk_secret1234"
        )


def test_redact_covers_plain_url_encoded_and_truncates() -> None:
    text = "key=gsk_abc and gsk%5Fabc then " + "x" * 900

    cleaned = redact(text, "gsk_abc")

    assert "gsk_abc" not in cleaned
    assert "gsk%5Fabc" not in cleaned
    assert len(cleaned) <= 500
