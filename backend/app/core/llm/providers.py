"""Provider adapters for the vault (ADR-0006, ADR-0020).

Chat goes through the maintained LangChain integrations (`ChatGroq`,
`ChatOpenRouter`), Whisper through the native `groq` SDK (LangChain has no
STT), and embeddings through the native `google-genai` SDK. This module is
still the only place that knows a provider: callers send a `ProviderOp` and
receive a `ProviderResult`, and `llm_key_service.call_with_key` owns key
rotation, quota reservation and the usage log around it.

Structured generation is Pydantic-first: pass `schema=` on the op and the
chat adapters call `with_structured_output(schema, include_raw=True)`, so the
model's output is validated against the schema by the provider integration
itself instead of by parsing JSON out of a prompt. `structured` is None when
the provider returned unparseable output (the raw message is kept in `text`
and the caller decides whether that is fatal); token usage is still reported
from the raw message so the usage log stays accurate.

Every SDK client is built with `max_retries=0`: the vault's accounting is
"one logical attempt = one provider attempt logged", and a library-level
retry would silently multiply calls against a cooling-down key.

Secrets travel as explicit `api_key=` constructor arguments (never env vars)
and every diagnostic is redacted before it can reach the usage log.
"""

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel

from app.models.llm_key import LlmCallOutcome


@dataclass(frozen=True)
class ProviderSegment:
    """One timed caption line returned by a speech-to-text provider."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class ProviderOp:
    """A provider-agnostic request.

    ``chat`` and ``embed`` use ``text``; ``transcribe`` uses ``audio_path``.
    ``schema`` (chat only) asks for Pydantic structured output; ``dimensions``
    and ``task_type`` (embed only) map to Gemini's embedding config.
    """

    kind: Literal["chat", "embed", "transcribe"]
    model: str
    text: str = ""
    max_tokens: int = 8
    audio_path: str | None = None
    language: str | None = None
    temperature: float | None = None
    timeout_sec: float | None = None
    json_mode: bool = False
    dimensions: int | None = None
    task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] | None = None
    schema: type[BaseModel] | None = None


@dataclass(frozen=True)
class ProviderResult:
    tokens_in: int | None = None
    tokens_out: int | None = None
    text: str | None = None
    segments: tuple[ProviderSegment, ...] = field(default_factory=tuple)
    duration: float | None = None
    embedding: tuple[float, ...] | None = None
    structured: BaseModel | None = None


class UnsupportedOperation(Exception):
    """This adapter cannot perform the operation. A code error, not a key
    failure: it must never disable a key."""


class ProviderFailure(Exception):
    """A classified provider attempt that failed."""

    def __init__(self, outcome: LlmCallOutcome, diagnostic: str) -> None:
        self.outcome = outcome
        self.diagnostic = diagnostic
        super().__init__(diagnostic)


class ProviderPayloadTooLarge(ProviderFailure):
    """HTTP 413: the request body is over the provider's upload limit.

    The credential is fine, so the vault must not cool it down or disable it;
    the caller (the transcription worker) maps this to ``audio_chunk_too_large``.
    """


class ProviderClient(Protocol):
    op_kind: Literal["chat", "embed"]

    async def call(self, op: ProviderOp, api_key: str) -> ProviderResult: ...


def redact(value: str, api_key: str) -> str:
    """Remove the secret from any text before it is stored or returned.

    Over-encoded spellings matter: a provider (or an httpx exception) can
    echo the key URL-encoded with ``_`` written as ``%5F``.
    """
    from urllib.parse import quote

    forms = {
        api_key,
        api_key.replace("_", "%5F"),
        api_key.replace("_", "%5f"),
        quote(api_key, safe=""),
    }
    for form in forms:
        if form:
            value = value.replace(form, "[redacted]")
    return value[:500]


def _status_of(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    return value if isinstance(value, int) else None


def classify_failure(exc: BaseException, api_key: str) -> ProviderFailure:
    """Map one SDK exception to the vault's outcome vocabulary (duck-typed
    across the Groq/OpenRouter/Google SDK exception families)."""
    from app.models.llm_key import LlmCallOutcome

    status = _status_of(exc)
    diagnostic = redact(str(exc) or exc.__class__.__name__, api_key)
    if status == 413:
        return ProviderPayloadTooLarge(LlmCallOutcome.client_error, diagnostic)
    if status == 429:
        return ProviderFailure(LlmCallOutcome.rate_limited, diagnostic)
    if status is not None and status >= 500:
        return ProviderFailure(LlmCallOutcome.provider_error, diagnostic)
    if status is not None and 400 <= status < 500:
        return ProviderFailure(LlmCallOutcome.client_error, diagnostic)
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return ProviderFailure(LlmCallOutcome.network_error, diagnostic)
    if exc.__class__.__name__ in {
        "APITimeoutError",
        "APIConnectionError",
        "ConnectError",
        "TimeoutException",
    }:
        return ProviderFailure(LlmCallOutcome.network_error, diagnostic)
    # Unknown provider-side failure: treat as a provider error (cooldown +
    # rotate) rather than letting an unredacted message escape the adapter.
    return ProviderFailure(LlmCallOutcome.provider_error, diagnostic)


def _message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "".join(parts)
    return str(content or "")


def _message_tokens(message: Any) -> tuple[int | None, int | None]:
    usage = getattr(message, "usage_metadata", None)
    if isinstance(usage, dict):
        incoming = usage.get("input_tokens")
        outgoing = usage.get("output_tokens")
        return (
            incoming if isinstance(incoming, int) else None,
            outgoing if isinstance(outgoing, int) else None,
        )
    metadata = getattr(message, "response_metadata", None) or {}
    usage = metadata.get("token_usage") if isinstance(metadata, dict) else None
    if isinstance(usage, dict):
        incoming = usage.get("prompt_tokens", usage.get("input_tokens"))
        outgoing = usage.get("completion_tokens", usage.get("output_tokens"))
        return (
            incoming if isinstance(incoming, int) else None,
            outgoing if isinstance(outgoing, int) else None,
        )
    return None, None


async def _close_client(client: Any, attr: str) -> None:
    close = getattr(client, attr, None)
    if callable(close):
        result = close()
        if inspect.isawaitable(result):
            await result


async def _close_chat_model(model: BaseChatModel) -> None:
    """Close the SDK client LangChain created lazily for chat calls.

    ChatGroq builds a groq AsyncGroq whose httpx client has an async
    __del__; in a Celery task asyncio.run closes the loop right after the
    task, so an unclosed client logs "Task exception was never retrieved /
    Event loop is closed". ChatOpenRouter keeps httpx clients on its
    sdk_configuration. Closing both shapes inside the task keeps worker
    logs clean and releases sockets promptly.
    """
    groq_async = getattr(getattr(model, "async_client", None), "_client", None)
    if groq_async is not None:
        await _close_client(groq_async, "close")
    groq_sync = getattr(getattr(model, "client", None), "_client", None)
    if groq_sync is not None:
        await _close_client(groq_sync, "close")
    sdk_configuration = getattr(getattr(model, "client", None), "sdk_configuration", None)
    if sdk_configuration is not None:
        await _close_client(getattr(sdk_configuration, "async_client", None), "aclose")
        await _close_client(getattr(sdk_configuration, "client", None), "close")
    # ChatOpenAI keeps the official OpenAI SDK clients on root_client /
    # root_async_client (its client/async_client are resource facades).
    await _close_client(getattr(model, "root_async_client", None), "close")
    await _close_client(getattr(model, "root_client", None), "close")


async def _run_chat(
    model: BaseChatModel, op: ProviderOp, api_key: str
) -> ProviderResult:
    try:
        if op.schema is not None:
            runnable = model.with_structured_output(op.schema, include_raw=True)
            raw = await runnable.ainvoke(op.text)
            message = raw.get("raw") if isinstance(raw, dict) else None
            parsed = raw.get("parsed") if isinstance(raw, dict) else None
            tokens_in, tokens_out = (
                _message_tokens(message) if message is not None else (None, None)
            )
            return ProviderResult(
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                text=_message_text(message) if message is not None else "",
                structured=parsed if isinstance(parsed, BaseModel) else None,
            )
        message = await model.ainvoke(op.text)
    except UnsupportedOperation:
        raise
    except ProviderFailure:
        raise
    except Exception as exc:
        raise classify_failure(exc, api_key) from None
    finally:
        await _close_chat_model(model)
    tokens_in, tokens_out = _message_tokens(message)
    return ProviderResult(
        tokens_in=tokens_in, tokens_out=tokens_out, text=_message_text(message)
    )


def _chat_kwargs(
    op: ProviderOp,
    *,
    transport: httpx.AsyncBaseTransport | None,
    http_key: str,
    timeout: float | int | None,
) -> dict[str, Any]:
    """Shared LangChain chat-model kwargs (timeout unit differs per provider)."""
    kwargs: dict[str, Any] = {}
    if op.json_mode and op.schema is None:
        kwargs["model_kwargs"] = {"response_format": {"type": "json_object"}}
    if transport is not None:
        kwargs[http_key] = httpx.AsyncClient(transport=transport)
    if op.temperature is not None:
        kwargs["temperature"] = op.temperature
    if op.max_tokens:
        kwargs["max_tokens"] = op.max_tokens
    if timeout:
        kwargs["timeout"] = timeout
    return kwargs


class GroqClient:
    """Groq chat via LangChain; Whisper via the native Groq SDK."""

    op_kind: Literal["chat", "embed"] = "chat"

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        chat_factory: Callable[[ProviderOp, str], BaseChatModel] | None = None,
    ) -> None:
        self._transport = transport
        self._chat_factory = chat_factory

    def _chat_model(self, op: ProviderOp, api_key: str) -> BaseChatModel:
        if self._chat_factory is not None:
            return self._chat_factory(op, api_key)
        from langchain_groq import ChatGroq

        kwargs = _chat_kwargs(
            op,
            transport=self._transport,
            http_key="http_async_client",
            timeout=op.timeout_sec or None,
        )
        return ChatGroq(
            model=op.model,
            api_key=api_key,
            max_retries=0,
            **kwargs,
        )

    async def call(self, op: ProviderOp, api_key: str) -> ProviderResult:
        if op.kind == "chat":
            return await _run_chat(self._chat_model(op, api_key), op, api_key)
        if op.kind == "transcribe":
            return await self._transcribe(op, api_key)
        raise UnsupportedOperation(f"Groq cannot handle {op.kind}.")

    async def _transcribe(self, op: ProviderOp, api_key: str) -> ProviderResult:
        if not op.audio_path:
            raise UnsupportedOperation("Transcription needs an audio file.")
        from groq import AsyncGroq

        kwargs: dict[str, Any] = {}
        if self._transport is not None:
            kwargs["http_client"] = httpx.AsyncClient(transport=self._transport)
        client = AsyncGroq(
            api_key=api_key,
            timeout=op.timeout_sec,
            max_retries=0,
            **kwargs,
        )
        try:
            create_kwargs: dict[str, Any] = {
                "file": Path(op.audio_path),
                "model": op.model,
                "response_format": "verbose_json",
                "timestamp_granularities": ["segment"],
            }
            if op.language:
                create_kwargs["language"] = op.language
            if op.temperature is not None:
                create_kwargs["temperature"] = op.temperature
            result = await client.audio.transcriptions.create(**create_kwargs)
        except Exception as exc:
            raise classify_failure(exc, api_key) from None
        finally:
            await client.close()
        segments: list[ProviderSegment] = []
        for item in getattr(result, "segments", None) or []:
            # The groq SDK surfaces verbose segments as plain dicts.
            if isinstance(item, dict):
                start, end, text = item.get("start"), item.get("end"), item.get("text")
            else:
                start = getattr(item, "start", None)
                end = getattr(item, "end", None)
                text = getattr(item, "text", None)
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
                continue
            if not isinstance(text, str):
                continue
            segments.append(
                ProviderSegment(start=float(start), end=float(end), text=text.strip())
            )
        duration = getattr(result, "duration", None)
        return ProviderResult(
            text=str(getattr(result, "text", "") or ""),
            segments=tuple(segments),
            duration=float(duration)
            if isinstance(duration, (int, float))
            else None,
        )


class OpenRouterClient:
    """OpenRouter chat via the LangChain integration (official SDK inside)."""

    op_kind: Literal["chat", "embed"] = "chat"

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        chat_factory: Callable[[ProviderOp, str], BaseChatModel] | None = None,
    ) -> None:
        self._transport = transport
        self._chat_factory = chat_factory

    def _chat_model(self, op: ProviderOp, api_key: str) -> BaseChatModel:
        if self._chat_factory is not None:
            return self._chat_factory(op, api_key)
        from langchain_openrouter import ChatOpenRouter

        # ChatOpenRouter takes timeout in milliseconds (Groq: seconds).
        kwargs = _chat_kwargs(
            op,
            transport=self._transport,
            http_key="http_client",
            timeout=int(op.timeout_sec * 1000) if op.timeout_sec else None,
        )
        return ChatOpenRouter(
            model=op.model,
            api_key=api_key,
            max_retries=0,
            **kwargs,
        )

    async def call(self, op: ProviderOp, api_key: str) -> ProviderResult:
        if op.kind != "chat":
            raise UnsupportedOperation(f"OpenRouter cannot handle {op.kind}.")
        return await _run_chat(self._chat_model(op, api_key), op, api_key)


class ExperientialLabsClient:
    """OpenAI-compatible chat via LangChain's ChatOpenAI integration."""

    op_kind: Literal["chat", "embed"] = "chat"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        chat_factory: Callable[[ProviderOp, str], BaseChatModel] | None = None,
    ) -> None:
        self._base_url = base_url
        self._transport = transport
        self._chat_factory = chat_factory

    def _chat_model(self, op: ProviderOp, api_key: str) -> BaseChatModel:
        if self._chat_factory is not None:
            return self._chat_factory(op, api_key)
        from langchain_openai import ChatOpenAI

        from app.core.config import get_settings

        kwargs = _chat_kwargs(
            op,
            transport=self._transport,
            http_key="http_async_client",
            timeout=op.timeout_sec or None,
        )
        return ChatOpenAI(
            model=op.model,
            api_key=api_key,
            base_url=self._base_url or get_settings().EXPERIENTIALLABS_BASE_URL,
            max_retries=0,
            **kwargs,
        )

    async def call(self, op: ProviderOp, api_key: str) -> ProviderResult:
        if op.kind != "chat":
            raise UnsupportedOperation(
                f"Experiential Labs cannot handle {op.kind}."
            )
        return await _run_chat(self._chat_model(op, api_key), op, api_key)


class GeminiClient:
    """Gemini embeddings via the native google-genai SDK (ADR-0020)."""

    op_kind: Literal["chat", "embed"] = "embed"

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def call(self, op: ProviderOp, api_key: str) -> ProviderResult:
        if op.kind != "embed":
            raise UnsupportedOperation(f"Gemini cannot handle {op.kind}.")
        from google import genai
        from google.genai import types

        http_options: dict[str, Any] = {
            # One attempt total: the vault owns retries/rotation (ADR-0020).
            "retry_options": types.HttpRetryOptions(attempts=1),
        }
        if self._transport is not None:
            http_options["httpx_async_client"] = httpx.AsyncClient(
                transport=self._transport
            )
        if op.timeout_sec:
            http_options["timeout"] = int(op.timeout_sec * 1000)
        config = types.EmbedContentConfig(
            output_dimensionality=op.dimensions,
            task_type=op.task_type,
        )
        try:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(**http_options),
            )
            async with client.aio as aio:
                result = await aio.models.embed_content(
                    model=op.model,
                    contents=op.text,
                    config=config,
                )
        except Exception as exc:
            raise classify_failure(exc, api_key) from None
        embeddings = getattr(result, "embeddings", None) or []
        values = getattr(embeddings[0], "values", None) if embeddings else None
        if not values:
            from app.models.llm_key import LlmCallOutcome

            raise ProviderFailure(
                LlmCallOutcome.provider_error, "Provider returned no embedding."
            )
        return ProviderResult(embedding=tuple(float(v) for v in values))


def build_provider_clients(
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, ProviderClient]:
    """Production registry; tests replace this dependency with fakes."""
    return {
        "groq": GroqClient(transport=transport),
        "openrouter": OpenRouterClient(transport=transport),
        "gemini": GeminiClient(transport=transport),
        "experientiallabs": ExperientialLabsClient(transport=transport),
    }
