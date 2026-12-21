"""Embedding adapters: Local ONNX (fastembed default), OpenAI-compatible, and Gemini."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

from app.config import DEFAULT_EMBEDDING_MODEL, DEFAULT_FASTEMBED_CACHE_DIR, AppConfig
from app.llm.gemini import DEFAULT_GEMINI_BASE_URL
from app.llm.types import EmbeddingAdapter

DEFAULT_LOCAL_DIMENSIONS = 384
DEFAULT_BGE_M3_DIMENSIONS = 1024
DEFAULT_GEMINI_EMBEDDING_MODEL = "text-embedding-004"
DEFAULT_GEMINI_EMBEDDING_DIMENSIONS = 768
DEFAULT_BATCH_SIZE = 64

_KNOWN_MODEL_DIMS: dict[str, int] = {
    "intfloat/multilingual-e5-small": 384,
    "intfloat/multilingual-e5-base": 768,
    "intfloat/multilingual-e5-large": 1024,
    "baai/bge-small-en-v1.5": 384,
    "baai/bge-base-en-v1.5": 768,
    "baai/bge-large-en-v1.5": 1024,
    "baai/bge-m3": 1024,
    "text-embedding-004": 768,
    "gemini-embedding-001": 3072,
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
}


def _infer_dimensions(model: str, fallback: int) -> int:
    return _KNOWN_MODEL_DIMS.get(model.strip().lower(), fallback)


def _build_embeddings_url(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    if cleaned.endswith("/embeddings"):
        return cleaned
    return f"{cleaned}/embeddings"


def register_custom_fastembed_models() -> None:
    """Register supported custom ONNX models (e.g. multilingual-e5-small) with fastembed."""
    from fastembed import TextEmbedding  # type: ignore[import-untyped]
    from fastembed.common.model_description import (  # type: ignore[import-untyped]
        ModelSource,
        PoolingType,
    )

    supported = {str(m.get("model", "")).lower() for m in TextEmbedding.list_supported_models()}
    if "intfloat/multilingual-e5-small" not in supported:
        TextEmbedding.add_custom_model(
            model="intfloat/multilingual-e5-small",
            pooling=PoolingType.MEAN,
            normalization=True,
            sources=ModelSource(hf="Xenova/multilingual-e5-small"),
            dim=384,
            model_file="onnx/model_quantized.onnx",
            description="Multilingual E5 Small (int8 quantized ONNX, 384-dim, VI/EN)",
            license="mit",
            size_in_gb=0.12,
        )


class LocalONNXEmbeddingAdapter:
    """Default $0 offline local ONNX embedding adapter powered by `fastembed`."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_EMBEDDING_MODEL,
        cache_dir: str | None = None,
        dimensions: int | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        model_factory: Callable[[str, str | None], Any] | None = None,
    ) -> None:
        self._model = model
        self._cache_dir = (
            cache_dir
            or os.environ.get("FASTEMBED_CACHE_PATH")
            or os.environ.get("FASTEMBED_CACHE_DIR")
            or DEFAULT_FASTEMBED_CACHE_DIR
        )
        self._dimensions = (
            dimensions
            if dimensions is not None
            else _infer_dimensions(model, DEFAULT_LOCAL_DIMENSIONS)
        )
        self._batch_size = max(1, batch_size)
        self._model_factory = model_factory
        self._embedder: Any | None = None

    @property
    def provider(self) -> str:
        return "local"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def cache_dir(self) -> str:
        return self._cache_dir

    def _get_or_load_embedder(self) -> Any:
        if self._embedder is not None:
            return self._embedder
        if self._model_factory is not None:
            self._embedder = self._model_factory(self._model, self._cache_dir)
            return self._embedder

        from fastembed import TextEmbedding  # type: ignore[import-untyped]

        register_custom_fastembed_models()
        self._embedder = TextEmbedding(
            model_name=self._model,
            cache_dir=self._cache_dir,
        )
        return self._embedder

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        embedder = self._get_or_load_embedder()
        raw_vectors = list(embedder.embed(texts, batch_size=self._batch_size))
        if len(raw_vectors) != len(texts):
            raise RuntimeError(
                f'Local ONNX embedding model "{self._model}" returned '
                f"{len(raw_vectors)} vectors for {len(texts)} texts."
            )
        result: list[list[float]] = []
        for vec in raw_vectors:
            if hasattr(vec, "tolist"):
                as_list = [float(x) for x in vec.tolist()]
            else:
                as_list = [float(x) for x in vec]
            result.append(as_list)
        if result:
            self._dimensions = len(result[0])
        return result

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await asyncio.to_thread(self._embed_sync, list(texts))

    async def embed_one(self, text: str) -> list[float]:
        vectors = await self.embed([text])
        return vectors[0]


class OpenAICompatibleEmbeddingAdapter:
    """OpenAI-compatible `/v1/embeddings` adapter with out-of-order index sorting."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        dimensions: int | None = None,
        send_dimensions: bool = False,
        batch_size: int = DEFAULT_BATCH_SIZE,
        extra_headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("OpenAICompatibleEmbeddingAdapter requires base_url to be configured.")
        if not model:
            raise ValueError("OpenAICompatibleEmbeddingAdapter requires model to be configured.")
        self._endpoint_url = _build_embeddings_url(base_url)
        self._api_key = api_key
        self._model = model
        self._dimensions = (
            dimensions
            if dimensions is not None
            else _infer_dimensions(model, DEFAULT_BGE_M3_DIMENSIONS)
        )
        self._send_dimensions = send_dimensions
        self._batch_size = max(1, batch_size)
        self._extra_headers = dict(extra_headers or {})
        self._http_client = http_client

    @property
    def provider(self) -> str:
        return "openai-compatible"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        headers = {"Content-Type": "application/json", **self._extra_headers}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=30.0)
        output: list[list[float]] = []

        try:
            for i in range(0, len(texts), self._batch_size):
                batch = texts[i : i + self._batch_size]
                body: dict[str, Any] = {"model": self._model, "input": batch}
                if self._send_dimensions:
                    body["dimensions"] = self._dimensions

                response = await client.post(self._endpoint_url, headers=headers, json=body)
                if response.status_code < 200 or response.status_code >= 300:
                    raise RuntimeError(
                        f'Embedding provider "openai-compatible" returned HTTP '
                        f"{response.status_code}: {response.text[:400]}"
                    )

                data = response.json()
                items = data.get("data") if isinstance(data, dict) else None
                if not isinstance(items, list) or len(items) != len(batch):
                    raise RuntimeError(
                        f'Embedding provider "openai-compatible" returned '
                        f"{len(items) if isinstance(items, list) else 0} vectors for batch of {len(batch)}."
                    )

                ordered = sorted(items, key=lambda item: int(item.get("index", 0)))
                for item in ordered:
                    emb = item.get("embedding")
                    if not isinstance(emb, list):
                        raise RuntimeError(
                            'Embedding provider "openai-compatible" returned an invalid embedding vector.'
                        )
                    output.append([float(x) for x in emb])
        finally:
            if owns_client:
                await client.aclose()

        return output

    async def embed_one(self, text: str) -> list[float]:
        vectors = await self.embed([text])
        return vectors[0]


class GeminiEmbeddingAdapter:
    """Google AI Studio Gemini embedding adapter (`batchEmbedContents`)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_GEMINI_EMBEDDING_MODEL,
        base_url: str | None = None,
        dimensions: int | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        extra_headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("GeminiEmbeddingAdapter requires api_key to be configured.")
        self._api_key = api_key
        self._model = model[7:] if model.startswith("models/") else model
        self._base_url = (base_url or DEFAULT_GEMINI_BASE_URL).rstrip("/")
        self._dimensions = (
            dimensions
            if dimensions is not None
            else _infer_dimensions(self._model, DEFAULT_GEMINI_EMBEDDING_DIMENSIONS)
        )
        self._batch_size = max(1, batch_size)
        self._extra_headers = dict(extra_headers or {})
        self._http_client = http_client

    @property
    def provider(self) -> str:
        return "gemini"

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _build_batch_url(self) -> str:
        return f"{self._base_url}/models/{quote(self._model, safe='')}:batchEmbedContents"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
            **self._extra_headers,
        }
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=30.0)
        output: list[list[float]] = []

        try:
            for i in range(0, len(texts), self._batch_size):
                batch = texts[i : i + self._batch_size]
                body = {
                    "requests": [
                        {
                            "model": f"models/{self._model}",
                            "content": {"parts": [{"text": text}]},
                        }
                        for text in batch
                    ]
                }
                response = await client.post(self._build_batch_url(), headers=headers, json=body)
                if response.status_code < 200 or response.status_code >= 300:
                    raise RuntimeError(
                        f'Embedding provider "gemini" returned HTTP '
                        f"{response.status_code}: {response.text[:400]}"
                    )
                data = response.json()
                embeddings = data.get("embeddings") if isinstance(data, dict) else None
                if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                    raise RuntimeError(
                        f'Embedding provider "gemini" returned '
                        f"{len(embeddings) if isinstance(embeddings, list) else 0} vectors for batch of {len(batch)}."
                    )
                for item in embeddings:
                    values = item.get("values") if isinstance(item, dict) else None
                    if not isinstance(values, list):
                        raise RuntimeError(
                            'Embedding provider "gemini" returned an invalid embedding vector.'
                        )
                    output.append([float(x) for x in values])
        finally:
            if owns_client:
                await client.aclose()

        return output

    async def embed_one(self, text: str) -> list[float]:
        vectors = await self.embed([text])
        return vectors[0]


def create_embedding_adapter(
    config: AppConfig,
    *,
    http_client: httpx.AsyncClient | None = None,
    send_dimensions: bool = False,
    local_model_factory: Callable[[str, str | None], Any] | None = None,
) -> EmbeddingAdapter:
    """Create the configured embedding adapter (defaults to Local ONNX `fastembed`)."""
    if config.embedding_provider == "local":
        return LocalONNXEmbeddingAdapter(
            model=config.embedding_model,
            cache_dir=os.environ.get("FASTEMBED_CACHE_PATH") or config.fastembed_cache_dir,
            model_factory=local_model_factory,
        )

    if config.embedding_provider == "gemini":
        api_key = config.embedding_api_key or config.gemini_api_key or config.llm_api_key
        if not api_key:
            raise ValueError(
                'EMBEDDING_PROVIDER="gemini" requires EMBEDDING_API_KEY (or GEMINI_API_KEY) to be configured.'
            )
        model = (
            config.embedding_model
            if config.embedding_model != DEFAULT_EMBEDDING_MODEL
            else DEFAULT_GEMINI_EMBEDDING_MODEL
        )
        return GeminiEmbeddingAdapter(
            api_key=api_key,
            model=model,
            base_url=config.embedding_base_url,
            http_client=http_client,
        )

    if not config.embedding_base_url:
        raise ValueError(
            'EMBEDDING_PROVIDER="openai-compatible" requires EMBEDDING_BASE_URL to be configured.'
        )
    return OpenAICompatibleEmbeddingAdapter(
        base_url=config.embedding_base_url,
        api_key=config.embedding_api_key or config.llm_api_key,
        model=config.embedding_model,
        send_dimensions=send_dimensions,
        http_client=http_client,
    )
