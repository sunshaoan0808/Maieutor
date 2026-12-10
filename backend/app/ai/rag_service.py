"""RAG 服务：基于 ChromaDB 的本地向量检索。"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from typing import Any, Callable, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

import httpx

from app.config import settings
from app.services.text_chunker import TextChunkSplitter
from app.utils.error_safety import safe_error_diagnostic, safe_exception_summary
from app.utils.secret_crypto import decrypt_secret, encrypt_secret
from app.utils.outbound_url import validate_ai_provider_url
from app.utils.paths import get_chromadb_dir, get_data_dir
from app.ai.emrank_backup import (
    configured_emrank_backup,
    is_retryable_embedding_error,
    metadata_matches_identity,
    vector_matches_dimension,
)


class EmbeddingDimensionMismatch(ValueError):
    """A provider returned a vector incompatible with its target index."""


class BackupEmbeddingDimensionMismatch(EmbeddingDimensionMismatch):
    """The optional EMRank backup failed its explicit dimension gate."""


VECTOR_INCOMPATIBLE_MESSAGE = (
    "检测到 Embedding 向量维度与现有向量索引不一致，已暂停语义检索并回退到关键词检索；"
    "旧索引清理后请重建资料索引。"
)


def _is_public_deployment() -> bool:
    import os
    return settings.ENVIRONMENT.lower() in {"prod", "production"} or bool(os.environ.get("DB_PASSWORD"))


def _get_rag_settings_path(user_id: Optional[int] = None):
    if user_id is not None:
        return get_data_dir() / "rag_settings" / f"user_{int(user_id)}.json"
    return get_data_dir() / "rag_settings.json"


def _read_rag_settings_file(path) -> Dict[str, Any]:
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if "api_key" in data:
                    data["api_key"] = decrypt_secret(data.get("api_key"))
                return data
        except Exception as e:
            logger.warning("读取 RAG 配置文件失败: %s", safe_exception_summary(e))
    return {}


def load_rag_settings(user_id: Optional[int] = None) -> Dict[str, Any]:
    """读取 RAG embedding 配置；传入 user_id 时优先读取该用户独立配置。"""
    if user_id is not None:
        user_data = _read_rag_settings_file(_get_rag_settings_path(user_id))
        if user_data:
            return user_data
        if _is_public_deployment():
            return {}
        return _read_rag_settings_file(_get_rag_settings_path(None))
    return _read_rag_settings_file(_get_rag_settings_path(None))


def has_user_rag_api_key(user_id: Optional[int]) -> bool:
    """Return True only when this specific user saved their own personal Embedding API key."""
    if user_id is None:
        return False
    user_data = _read_rag_settings_file(_get_rag_settings_path(user_id))
    return bool(str(user_data.get("api_key") or "").strip())


def save_rag_settings(data: Dict[str, Any], user_id: Optional[int] = None) -> None:
    """将 RAG embedding 配置写入对应文件（支持按 user_id 独立存储）。"""
    path = _get_rag_settings_path(user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(data)
    if payload.get("api_key"):
        payload["api_key"] = encrypt_secret(str(payload["api_key"]))
    tmp_path = path.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    tmp_path.replace(path)


class OpenAICompatibleEmbedding:
    """Small OpenAI-compatible embedding client with tolerant response parsing.

    LlamaIndex delegates to the OpenAI SDK, which can surface obscure attribute
    errors when a relay returns JSON as a string. This client keeps RAG on the
    simple /embeddings contract and validates the shape before Chroma sees it.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float = 30.0,
        batch_size: int = 32,
        input_type_document: str = "",
        input_type_query: str = "",
    ) -> None:
        self.api_key = api_key
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.model = model
        self.timeout = timeout
        self.batch_size = max(1, min(int(batch_size), 128))
        # 非对称模型（如 NVIDIA nemotron-embed）必须显式声明输入类型；
        # 为空时不发送，兼容 OpenAI text-embedding-* 这类对称模型。
        self.input_type_document = (input_type_document or "").strip()
        self.input_type_query = (input_type_query or "").strip()

    @property
    def embeddings_url(self) -> str:
        if self.base_url.endswith("/embeddings"):
            return self.base_url
        return f"{self.base_url}/embeddings"

    @staticmethod
    def _decode_json_string(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return value
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return value

    @classmethod
    def _extract_error_message(cls, payload: Any) -> str:
        payload = cls._decode_json_string(payload)
        if isinstance(payload, dict):
            detail = payload.get("error") or payload.get("detail") or payload.get("message")
            detail = cls._decode_json_string(detail)
            if isinstance(detail, dict):
                message = detail.get("message")
                if isinstance(message, str) and message.strip():
                    return message.strip()
            if isinstance(detail, str) and detail.strip():
                return detail.strip()
        return ""

    @classmethod
    def _extract_embeddings(cls, payload: Any, expected_count: int) -> List[List[float]]:
        payload = cls._decode_json_string(payload)
        if not isinstance(payload, dict):
            raise ValueError("Embedding 服务返回的数据格式不对：响应不是 JSON 对象。")

        data = cls._decode_json_string(payload.get("data"))
        if data is None and "embeddings" in payload:
            data = cls._decode_json_string(payload.get("embeddings"))

        if not isinstance(data, list):
            message = cls._extract_error_message(payload)
            suffix = f"：{message}" if message else "，缺少 data 数组。"
            raise ValueError(f"Embedding 服务返回的数据格式不对{suffix}")

        embeddings: List[List[float]] = []
        for item in data:
            item = cls._decode_json_string(item)
            embedding = item.get("embedding") if isinstance(item, dict) else item
            embedding = cls._decode_json_string(embedding)
            if not isinstance(embedding, list) or not embedding:
                raise ValueError("Embedding 服务返回的数据格式不对：embedding 不是数组。")
            try:
                embeddings.append([float(value) for value in embedding])
            except (TypeError, ValueError) as exc:
                raise ValueError("Embedding 服务返回的数据格式不对：embedding 包含非数字值。") from exc

        if len(embeddings) != expected_count:
            raise ValueError(
                f"Embedding 服务返回数量不匹配：请求 {expected_count} 条，返回 {len(embeddings)} 条。"
            )
        return embeddings

    def _request_embeddings(self, texts: Sequence[str], *, input_type: str = "") -> List[List[float]]:
        inputs = [str(text) for text in texts]
        payload = {"model": self.model, "input": inputs}
        if input_type:
            payload["input_type"] = input_type
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        # A validated provider URL must not be allowed to redirect to a
        # different host after the initial DNS/IP safety check.
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from app.utils.outbound_transport import create_ai_http_client

        timeout = self.timeout

        class PinnedEmbeddingTransport(httpx.BaseTransport):
            def handle_request(self, request):
                content = request.read()

                async def send():
                    async with create_ai_http_client(timeout=timeout) as client:
                        result = await client.request(request.method, str(request.url),
                            headers=request.headers, content=content)
                        # aread() is decoded; do not ask the sync response to
                        # decompress the buffered body a second time.
                        response_headers = [(key, value) for key, value in result.headers.multi_items()
                            if key.lower() not in {"content-encoding", "content-length", "transfer-encoding"}]
                        return httpx.Response(result.status_code, headers=response_headers,
                                              content=await result.aread(), request=request)

                # The embedding SDK exposes a synchronous interface. Bridge
                # to the shared pinning transport without nesting event loops.
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    return asyncio.run(send())
                with ThreadPoolExecutor(max_workers=1) as executor:
                    return executor.submit(lambda: asyncio.run(send())).result()

        with httpx.Client(timeout=self.timeout, transport=PinnedEmbeddingTransport(),
                          trust_env=False, follow_redirects=False) as client:
            response = client.post(self.embeddings_url, headers=headers, json=payload)

        try:
            body: Any = response.json()
        except ValueError:
            body = response.text

        if response.status_code >= 400:
            message = self._extract_error_message(body) or response.text.strip()
            raise ValueError(f"Embedding 服务请求失败 ({response.status_code}): {message}")

        return self._extract_embeddings(body, expected_count=len(inputs))

    def get_text_embedding(self, text: str) -> List[float]:
        return self._request_embeddings([text], input_type=self.input_type_query)[0]

    def get_text_embedding_batch(
        self,
        texts: Sequence[str],
        *,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> List[List[float]]:
        if not texts:
            return []
        total = len(texts)
        embeddings: List[List[float]] = []
        for start in range(0, total, self.batch_size):
            embeddings.extend(self._request_embeddings(
                texts[start:start + self.batch_size], input_type=self.input_type_document))
            if on_progress is not None:
                try:
                    on_progress(min(start + self.batch_size, total), total)
                except Exception:
                    pass
        return embeddings


def create_embedding_model(api_key: str, base_url: str, model: str) -> OpenAICompatibleEmbedding:
    return OpenAICompatibleEmbedding(
        api_key=api_key,
        base_url=base_url,
        model=model,
        input_type_document=getattr(settings, "RAG_EMBEDDING_INPUT_TYPE_DOCUMENT", "") or "",
        input_type_query=getattr(settings, "RAG_EMBEDDING_INPUT_TYPE_QUERY", "") or "",
    )


class RAGService:
    """单例 RAG 服务，封装文本分块与 ChromaDB。"""

    def __init__(self) -> None:
        self._initialized = False
        self._chroma_client = None
        self._collection = None
        self._embed_model = None
        self._splitter = None
        self._current_api_key: str = ""
        self._current_base_url: str = ""
        self._current_model: str = ""
        # The primary provider owns its own vector contract. EMRank, when
        # enabled, is always isolated in a separate explicitly dimensioned
        # collection; never impose that backup dimension on the primary index.
        self._expected_embedding_dimension: Optional[int] = None
        self._auto_vectorize: bool = True
        self._last_error: str = ""
        self._last_retrieval_status: Dict[str, Any] = {"ok": True, "mode": "not_run", "message": "尚未检索"}
        self._last_retrieval_status_by_user: Dict[str, Dict[str, Any]] = {}
        self._user_runtimes: Dict[int, Dict[str, Any]] = {}
        # Set when the embedding dimension no longer matches the shared
        # collection. Semantic reads and writes pause until the lifecycle
        # handler resets the collection and flags projections for rebuild.
        self._vector_incompatible = False
        self._incompatibility_handler: Optional[Callable[[], None]] = None

    @staticmethod
    def _user_collection_name(user_id: int) -> str:
        return f"{settings.RAG_COLLECTION_NAME}_u{int(user_id)}"

    def get_collection_identity(
        self,
        *,
        user_id: int,
        model: Optional[str] = None,
        dimension: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Return the explicit collection identity for a user/model contract."""
        from app.ai.emrank_backup import build_emrank_identity

        requested_model = model or self._current_model or settings.RAG_EMBEDDING_MODEL
        requested_dimension = (
            dimension
            if dimension is not None
            else self._expected_embedding_dimension
            or settings.RAG_EMRANK_EMBEDDING_DIMENSION
        )
        identity = build_emrank_identity(
            base_name=settings.RAG_COLLECTION_NAME,
            user_id=int(user_id),
            model=requested_model,
            dimension=requested_dimension,
        )
        return {
            "name": identity.collection_name,
            "user_id": identity.user_id,
            "model": identity.model,
            "dimension": identity.dimension,
            "version": identity.version,
            "metadata": identity.metadata,
        }

    def get_emrank_backup_config(self, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Return EMRank backup config only when its dimension is explicit."""
        return configured_emrank_backup(
            {
                "enabled": settings.RAG_EMRANK_ENABLED,
                "api_key": settings.RAG_EMRANK_API_KEY,
                "base_url": settings.RAG_EMRANK_BASE_URL,
                "model": settings.RAG_EMRANK_MODEL,
                "dimension": settings.RAG_EMRANK_EMBEDDING_DIMENSION,
            },
            base_collection_name=settings.RAG_COLLECTION_NAME,
            user_id=user_id,
        )

    def embedding_dimension_allowed(self, vector: Optional[Sequence[float]]) -> bool:
        """Gate vectors before Chroma; false means semantic fallback/refusal."""
        if self._expected_embedding_dimension is None:
            return True
        return vector_matches_dimension(vector, self._expected_embedding_dimension)

    def _ensure_chroma_client(self):
        if self._chroma_client is None:
            import chromadb

            chroma_path = str(get_chromadb_dir())
            self._chroma_client = chromadb.PersistentClient(path=chroma_path)
        return self._chroma_client

    def _ensure_chroma_collection(
        self,
        collection_name: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        client = self._ensure_chroma_client()
        if collection_name is not None:
            collection_metadata: Dict[str, Any] = {"hnsw:space": "cosine"}
            if self._expected_embedding_dimension:
                collection_metadata.update({
                    "embedding_dimension": self._expected_embedding_dimension,
                    "collection_version": "v2",
                })
            if metadata:
                collection_metadata.update(metadata)
            collection = client.get_or_create_collection(
                name=collection_name,
                metadata=collection_metadata,
            )
            if metadata and metadata.get("embedding_provider") == "emrank":
                if not metadata_matches_identity(
                    getattr(collection, "metadata", None),
                    user_id=int(metadata.get("user_id") or 0),
                    model=str(metadata.get("embedding_model") or ""),
                    dimension=int(metadata.get("embedding_dimension") or 0),
                ):
                    raise ValueError(
                        "EMRank collection metadata does not match the configured "
                        "user/model/dimension identity; refusing to use it"
                    )
            return collection
        if self._collection is None:
            self._collection = client.get_or_create_collection(
                name=settings.RAG_COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    def _reset_chroma_collection(self, collection_name: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None):
        client = self._ensure_chroma_client()
        target = collection_name or settings.RAG_COLLECTION_NAME
        try:
            client.delete_collection(name=target)
        except Exception as exc:
            text = str(exc).lower()
            if "does not exist" not in text and "not found" not in text:
                logger.warning("清空 RAG Chroma collection 时遇到异常: %s", safe_exception_summary(exc))
        collection_metadata = {"hnsw:space": "cosine"}
        if metadata:
            collection_metadata.update(metadata)
        created = client.get_or_create_collection(
            name=target,
            metadata=collection_metadata,
        )
        if collection_name is None:
            self._collection = created
        return created

    @staticmethod
    def _looks_like_dimension_mismatch(exc: Exception) -> bool:
        text = str(exc).lower()
        return (
            "dimension" in text
            and (
                "dimensionality" in text
                or "collection" in text
                or "embedding" in text
                or "expect" in text
            )
        )

    @property
    def vector_incompatible(self) -> bool:
        return self._vector_incompatible

    def set_incompatibility_handler(self, handler: Optional[Callable[[], None]]) -> None:
        """Register the callback that schedules a serialized collection reset."""
        self._incompatibility_handler = handler

    def clear_vector_incompatible(self) -> None:
        self._vector_incompatible = False

    def mark_vector_incompatible(self, exc: Exception, user_id: Optional[int] = None) -> None:
        """Pause semantic search after a dimension mismatch instead of wiping here.

        The collection is shared by every user, so it is reset only by the
        registered lifecycle handler, which also flags SQL projections.
        """
        first_detection = not self._vector_incompatible
        self._vector_incompatible = True
        self._last_error = VECTOR_INCOMPATIBLE_MESSAGE
        self._set_retrieval_status(
            {"ok": False, "mode": "fallback", "message": VECTOR_INCOMPATIBLE_MESSAGE},
            user_id,
        )
        if not first_detection:
            return
        logger.warning("RAG 向量维度与现有索引不一致，暂停语义检索: %s", safe_exception_summary(exc))
        if self._incompatibility_handler is not None:
            try:
                self._incompatibility_handler()
            except Exception as handler_exc:
                logger.warning("调度向量索引重置失败: %s", safe_exception_summary(handler_exc))

    async def reset_index(self, message: Optional[str] = None, user_id: Optional[int] = None) -> None:
        """清空 Chroma collection。用于 embedding 模型维度变化后的安全重建。"""
        if user_id is not None and (int(user_id) in self._user_runtimes or _get_rag_settings_path(user_id).exists()):
            cname = self._user_collection_name(int(user_id))
            rt = self._user_runtimes.get(int(user_id))
            metadata = rt.get("backup_collection_metadata") if rt else None
            col = await asyncio.to_thread(self._reset_chroma_collection, cname, metadata)
            rt = self._user_runtimes.get(int(user_id))
            if rt is not None:
                rt["collection"] = col
                rt["vector_incompatible"] = False
                rt["last_error"] = ""
            self._set_retrieval_status(
                {
                    "ok": False,
                    "mode": "fallback",
                    "message": message or "RAG 向量库已清空，请重新索引资料。",
                },
                user_id,
            )
            return

        await asyncio.to_thread(self._reset_chroma_collection)
        self._initialized = True
        self._vector_incompatible = False
        self._last_error = ""
        self._set_retrieval_status(
            {
                "ok": False,
                "mode": "fallback",
                "message": message or "RAG 向量库已清空，请重新索引资料。",
            },
            user_id,
        )

    # ------------------------------------------------------------------
    # 解析配置（用户独立 JSON > 全局配置）
    # ------------------------------------------------------------------

    def _resolve_config(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        """合并 JSON 文件与 config.py 的配置；传入 user_id 时使用该用户独立配置。"""
        file_cfg = load_rag_settings(user_id=user_id)
        if user_id is not None and _is_public_deployment():
            api_key = file_cfg.get("api_key") or ""
        else:
            api_key = file_cfg.get("api_key") or settings.OPENAI_API_KEY
        base_url = file_cfg.get("base_url") or settings.OPENAI_BASE_URL
        model = file_cfg.get("model") or settings.RAG_EMBEDDING_MODEL
        auto_vectorize = True if file_cfg.get("auto_vectorize") is None else bool(file_cfg.get("auto_vectorize"))
        chunk_size = file_cfg.get("chunk_size") or settings.RAG_CHUNK_SIZE
        chunk_overlap = file_cfg.get("chunk_overlap") or settings.RAG_CHUNK_OVERLAP
        top_k = file_cfg.get("top_k") or settings.RAG_TOP_K
        similarity_threshold = file_cfg.get("similarity_threshold") or settings.RAG_SIMILARITY_THRESHOLD
        embedding_enabled = bool(api_key)
        return {
            "api_key": api_key,
            "base_url": base_url,
            "model": model,
            "auto_vectorize": auto_vectorize,
            "chunk_size": int(chunk_size),
            "chunk_overlap": int(chunk_overlap),
            "top_k": int(top_k),
            "similarity_threshold": float(similarity_threshold),
            "embedding_enabled": embedding_enabled,
        }

    def _has_personal_settings(self, user_id: Optional[int]) -> bool:
        if user_id is None:
            return False
        uid = int(user_id)
        return uid in self._user_runtimes or _get_rag_settings_path(uid).exists()

    async def _ensure_user_runtime(self, user_id: int) -> Optional[Dict[str, Any]]:
        uid = int(user_id)
        existing = self._user_runtimes.get(uid)
        if existing is not None:
            return existing
        if not _get_rag_settings_path(uid).exists():
            # Legacy callers/tests may inject the process-wide runtime directly;
            # do not manufacture a per-user runtime that hides it.
            return None
        cfg = self._resolve_config(user_id=uid)
        if cfg["embedding_enabled"]:
            cfg["base_url"] = await validate_ai_provider_url(cfg["base_url"])
        emrank_cfg = self.get_emrank_backup_config(user_id=uid)
        # Keep the configured user provider as primary. EMRank owns a separate
        # versioned collection and is selected only after a primary request error.
        cname = self._user_collection_name(uid)
        embedding_dimension = None
        backup_collection = None
        if emrank_cfg is not None:
            backup_collection = await asyncio.to_thread(
                self._ensure_chroma_collection,
                emrank_cfg["collection_name"],
                emrank_cfg["collection_metadata"],
            )

        def _build():
            col = self._ensure_chroma_collection(cname)
            embed = (
                create_embedding_model(
                    api_key=cfg["api_key"],
                    base_url=cfg["base_url"],
                    model=cfg["model"],
                )
                if cfg["embedding_enabled"]
                else None
            )
            splitter = TextChunkSplitter(
                chunk_size=cfg["chunk_size"],
                chunk_overlap=cfg["chunk_overlap"],
            )
            return col, embed, splitter

        col, embed, splitter = await asyncio.to_thread(_build)
        rt = {
            "collection": col,
            "collection_name": cname,
            "embed_model": embed,
            "primary_embed_model": embed,
            "backup_embed_model": (
                create_embedding_model(
                    api_key=emrank_cfg["api_key"],
                    base_url=emrank_cfg["base_url"],
                    model=emrank_cfg["model"],
                ) if emrank_cfg else None
            ),
            "backup_collection": backup_collection,
            "backup_collection_name": emrank_cfg["collection_name"] if emrank_cfg else None,
            "backup_collection_metadata": emrank_cfg["collection_metadata"] if emrank_cfg else None,
            "backup_model": emrank_cfg["model"] if emrank_cfg else None,
            "backup_dimension": emrank_cfg["dimension"] if emrank_cfg else None,
            "splitter": splitter,
            "api_key": cfg["api_key"],
            "base_url": cfg["base_url"],
            "model": cfg["model"],
            "auto_vectorize": cfg["auto_vectorize"],
            "chunk_size": cfg["chunk_size"],
            "chunk_overlap": cfg["chunk_overlap"],
            "top_k": cfg["top_k"],
            "similarity_threshold": cfg["similarity_threshold"],
            "embedding_enabled": cfg["embedding_enabled"],
            "embedding_dimension": embedding_dimension,
            "vector_incompatible": False,
            "last_error": "",
            "initialized": False,
        }
        self._user_runtimes[uid] = rt
        return rt

    async def get_retrieval_runtime(self, user_id: Optional[int]) -> Optional[Dict[str, Any]]:
        """Return the user-scoped runtime used by all retrieval adapters."""
        if user_id is None:
            return None
        return await self._ensure_user_runtime(int(user_id))

    def get_user_runtime_snapshot(self, user_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if user_id is None:
            return None
        return self._user_runtimes.get(int(user_id))

    def is_auto_vectorize_enabled(self, user_id: Optional[int] = None) -> bool:
        """返回导入/更新资料时是否允许自动执行后台向量化。"""
        if user_id is not None:
            rt = self._user_runtimes.get(int(user_id))
            if rt is not None:
                return bool(rt.get("auto_vectorize", True))
            if _get_rag_settings_path(user_id).exists():
                return bool(self._resolve_config(user_id=user_id).get("auto_vectorize", True))
        if self._initialized:
            return bool(getattr(self, "_auto_vectorize", True))
        return bool(self._resolve_config().get("auto_vectorize", True))

    def _set_retrieval_status(self, status: Dict[str, Any], user_id: Optional[int] = None) -> None:
        safe_status = dict(status)
        self._last_retrieval_status = safe_status
        if user_id is not None:
            self._last_retrieval_status_by_user[str(user_id)] = safe_status

    def _get_retrieval_status(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        if user_id is not None:
            return self._last_retrieval_status_by_user.get(str(user_id), {"ok": True, "mode": "not_run", "message": "尚未检索"})
        return self._last_retrieval_status

    # ------------------------------------------------------------------
    # 初始化
    # ------------------------------------------------------------------

    _init_lock: asyncio.Lock = None  # type: ignore[assignment]

    async def initialize(self) -> None:
        """创建 ChromaDB PersistentClient、Embedding 模型、文本分割器。"""
        if self._initialized:
            return

        if RAGService._init_lock is None:
            RAGService._init_lock = asyncio.Lock()

        async with RAGService._init_lock:
            if self._initialized:
                return

            cfg = self._resolve_config()
            if cfg["embedding_enabled"]:
                cfg["base_url"] = await validate_ai_provider_url(cfg["base_url"])

            def _init():
                self._ensure_chroma_collection()

                self._embed_model = None
                if cfg["embedding_enabled"]:
                    self._embed_model = create_embedding_model(
                        api_key=cfg["api_key"],
                        base_url=cfg["base_url"],
                        model=cfg["model"],
                    )
                self._splitter = TextChunkSplitter(
                    chunk_size=cfg["chunk_size"],
                    chunk_overlap=cfg["chunk_overlap"],
                )

            await asyncio.to_thread(_init)
            self._current_api_key = cfg["api_key"]
            self._current_base_url = cfg["base_url"]
            self._current_model = cfg["model"]
            self._auto_vectorize = cfg["auto_vectorize"]
            self._chunk_size = cfg["chunk_size"]
            self._chunk_overlap = cfg["chunk_overlap"]
            self._top_k = cfg["top_k"]
            self._similarity_threshold = cfg["similarity_threshold"]
            self._embedding_enabled = cfg["embedding_enabled"]
            self._initialized = True
            if self._embedding_enabled:
                logger.info("RAG 服务初始化完成")
            else:
                logger.info("RAG 服务初始化完成，但未配置 embedding API Key；后台向量索引将跳过")

    # ------------------------------------------------------------------
    # 重新初始化（热更新配置，无需重启）
    # ------------------------------------------------------------------

    async def reinitialize(
        self,
        api_key: str,
        base_url: str,
        model: str,
        auto_vectorize: Optional[bool] = None,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
        top_k: Optional[int] = None,
        similarity_threshold: Optional[float] = None,
        user_id: Optional[int] = None,
    ) -> None:
        """使用新的 embedding 配置重建模型；传入 user_id 时仅热更新该用户独立实例。"""
        if api_key:
            base_url = await validate_ai_provider_url(base_url)

        if user_id is not None:
            uid = int(user_id)
            prev = self._user_runtimes.get(uid) or {}
            if not prev and not _get_rag_settings_path(uid).exists():
                # A caller may hot-configure a user before the first status or
                # retrieval call creates the lazy runtime.
                prev = {
                    "auto_vectorize": self._resolve_config().get("auto_vectorize", True),
                    "chunk_size": settings.RAG_CHUNK_SIZE,
                    "chunk_overlap": settings.RAG_CHUNK_OVERLAP,
                    "top_k": settings.RAG_TOP_K,
                    "similarity_threshold": settings.RAG_SIMILARITY_THRESHOLD,
                }
            new_chunk_size = int(chunk_size or prev.get("chunk_size") or settings.RAG_CHUNK_SIZE)
            new_chunk_overlap = int(
                chunk_overlap if chunk_overlap is not None else prev.get("chunk_overlap", settings.RAG_CHUNK_OVERLAP)
            )
            new_auto_vectorize = (
                bool(auto_vectorize)
                if auto_vectorize is not None
                else bool(prev.get("auto_vectorize", True))
            )
            old_base_url = (prev.get("base_url") or "").rstrip("/")
            old_model = prev.get("model") or ""
            old_chunk_size = prev.get("chunk_size")
            old_chunk_overlap = prev.get("chunk_overlap")
            new_base_url = (base_url or "").rstrip("/")
            should_reset_user_index = (
                bool(prev)
                and bool(api_key)
                and bool(old_model)
                and (
                    old_base_url != new_base_url
                    or old_model != model
                    or old_chunk_size != new_chunk_size
                    or old_chunk_overlap != new_chunk_overlap
                )
            )
            emrank_cfg = self.get_emrank_backup_config(user_id=uid)
            if emrank_cfg is not None:
                try:
                    emrank_cfg["base_url"] = await validate_ai_provider_url(emrank_cfg["base_url"])
                except Exception as exc:
                    logger.warning(
                        "EMRank 备用 Embedding 地址不可用，已禁用本次备用路由: %s",
                        safe_exception_summary(exc),
                    )
                    emrank_cfg = None
            # The user's configured provider remains primary. EMRank is not
            # selected from the model name; it is used only after a primary
            # request failure and always receives its own index identity.
            cname = self._user_collection_name(uid)
            self._expected_embedding_dimension = None

            def _reinit_user():
                embed = (
                    create_embedding_model(api_key=api_key, base_url=base_url, model=model)
                    if api_key
                    else None
                )
                col = self._ensure_chroma_collection(cname)
                backup_col = (
                    self._ensure_chroma_collection(
                        emrank_cfg["collection_name"],
                        emrank_cfg["collection_metadata"],
                    )
                    if emrank_cfg else None
                )
                backup_embed = (
                    create_embedding_model(
                        api_key=emrank_cfg["api_key"],
                        base_url=emrank_cfg["base_url"],
                        model=emrank_cfg["model"],
                    ) if emrank_cfg else None
                )
                splitter = TextChunkSplitter(
                    chunk_size=new_chunk_size,
                    chunk_overlap=new_chunk_overlap,
                )
                return col, embed, backup_col, backup_embed, splitter

            col, embed, backup_col, backup_embed, splitter = await asyncio.to_thread(_reinit_user)
            self._user_runtimes[uid] = {
                "collection": col,
                "collection_name": cname,
                "embed_model": embed,
                "primary_embed_model": embed,
                "backup_embed_model": backup_embed,
                "backup_collection": backup_col,
                "backup_collection_name": emrank_cfg["collection_name"] if emrank_cfg else None,
                "backup_collection_metadata": emrank_cfg["collection_metadata"] if emrank_cfg else None,
                "backup_model": emrank_cfg["model"] if emrank_cfg else None,
                "backup_dimension": emrank_cfg["dimension"] if emrank_cfg else None,
                "splitter": splitter,
                "api_key": api_key,
                "base_url": base_url,
                "model": model,
                "auto_vectorize": new_auto_vectorize,
                "chunk_size": new_chunk_size,
                "chunk_overlap": new_chunk_overlap,
                "top_k": top_k if top_k is not None else prev.get("top_k", settings.RAG_TOP_K),
                "similarity_threshold": (
                    similarity_threshold
                    if similarity_threshold is not None
                    else prev.get("similarity_threshold", settings.RAG_SIMILARITY_THRESHOLD)
                ),
                "embedding_enabled": bool(api_key),
                "embedding_dimension": None,
                "vector_incompatible": False,
                "last_error": "",
                "initialized": True,
            }
            if should_reset_user_index:
                await self.reset_index(
                    "RAG Embedding 配置已变更，旧向量库已清空；请重新索引资料以启用语义检索。",
                    user_id=uid,
                )
            else:
                status_msg = (
                    "RAG 配置已更新，尚未检索"
                    if api_key and new_auto_vectorize
                    else "RAG 配置已更新（已关闭自动向量化）"
                    if api_key
                    else "未配置 embedding API Key，将使用普通资料上下文 fallback"
                )
                self._set_retrieval_status(
                    {"ok": bool(api_key), "mode": "not_run", "message": status_msg},
                    uid,
                )
            logger.info(
                "用户独立 RAG 服务重新初始化完成 (user_id=%s, model=%s, embedding_enabled=%s, auto_vectorize=%s)",
                uid,
                model,
                bool(api_key),
                new_auto_vectorize,
            )
            return

        new_chunk_size = int(chunk_size or getattr(self, '_chunk_size', settings.RAG_CHUNK_SIZE))
        new_chunk_overlap = int(chunk_overlap or getattr(self, '_chunk_overlap', settings.RAG_CHUNK_OVERLAP))
        new_auto_vectorize = (
            bool(auto_vectorize)
            if auto_vectorize is not None
            else bool(getattr(self, '_auto_vectorize', True))
        )
        old_base_url = (getattr(self, '_current_base_url', "") or "").rstrip("/")
        old_model = getattr(self, '_current_model', "") or ""
        old_chunk_size = getattr(self, '_chunk_size', None)
        old_chunk_overlap = getattr(self, '_chunk_overlap', None)
        new_base_url = (base_url or "").rstrip("/")
        should_reset_index = (
            self._initialized
            and bool(api_key)
            and bool(old_model)
            and (
                old_base_url != new_base_url
                or old_model != model
                or old_chunk_size != new_chunk_size
                or old_chunk_overlap != new_chunk_overlap
            )
        )
        rebuild_splitter = (
            new_chunk_size != getattr(self, '_chunk_size', None)
            or new_chunk_overlap != getattr(self, '_chunk_overlap', None)
            or self._splitter is None
        )

        def _reinit():
            self._embed_model = None
            if api_key:
                self._embed_model = create_embedding_model(
                    api_key=api_key,
                    base_url=base_url,
                    model=model,
                )

            # 确保 ChromaDB client 和 collection 存在
            self._ensure_chroma_collection()
            if rebuild_splitter or self._splitter is None:
                self._splitter = TextChunkSplitter(
                    chunk_size=new_chunk_size,
                    chunk_overlap=new_chunk_overlap,
                )

        await asyncio.to_thread(_reinit)
        self._current_api_key = api_key
        self._current_base_url = base_url
        self._current_model = model
        self._auto_vectorize = new_auto_vectorize
        self._chunk_size = new_chunk_size
        self._chunk_overlap = new_chunk_overlap
        self._top_k = top_k if top_k is not None else getattr(self, '_top_k', settings.RAG_TOP_K)
        self._similarity_threshold = (
            similarity_threshold if similarity_threshold is not None
            else getattr(self, '_similarity_threshold', settings.RAG_SIMILARITY_THRESHOLD)
        )
        self._embedding_enabled = bool(api_key)
        self._initialized = True
        if should_reset_index:
            await self.reset_index(
                "RAG Embedding 配置已变更，旧向量库已清空；请重新索引资料以启用语义检索。"
            )
        else:
            status_msg = (
                "RAG 配置已更新，尚未检索"
                if api_key and new_auto_vectorize
                else "RAG 配置已更新（已关闭自动向量化）"
                if api_key
                else "未配置 embedding API Key，将使用普通资料上下文 fallback"
            )
            self._set_retrieval_status(
                {"ok": bool(api_key), "mode": "not_run", "message": status_msg}
            )
        logger.info(
            "RAG 服务重新初始化完成 (model=%s, embedding_enabled=%s, auto_vectorize=%s)",
            model,
            bool(api_key),
            new_auto_vectorize,
        )

    # ------------------------------------------------------------------
    # 索引
    # ------------------------------------------------------------------

    async def index_material(
        self,
        material_id: int,
        title: str,
        content: str,
        file_type: Optional[str] = None,
        user_id: Optional[int] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> int:
        """将资料内容切片并嵌入 ChromaDB，返回 chunk 数量。

        每个 chunk 只写一份向量；项目范围由 SQL 解析为资料 ID 后再过滤，
        因此资料加入或移出项目不需要重新嵌入。
        """
        from app.services.rag_provider_consent import rag_embedding_user_allowed
        if not rag_embedding_user_allowed(user_id):
            return 0
        if not content:
            return 0

        user_rt = await self._ensure_user_runtime(int(user_id)) if user_id is not None else None
        if user_rt is not None:
            embed_model = user_rt["embed_model"]
            collection = user_rt["collection"]
            splitter_obj = user_rt["splitter"]
            chunk_size_val = user_rt["chunk_size"]
            chunk_overlap_val = user_rt["chunk_overlap"]
            expected_dimension = user_rt.get("embedding_dimension")
            if embed_model is None:
                logger.info("RAG 索引跳过资料 id=%s：用户 %s 未配置 embedding API Key", material_id, user_id)
                return 0
            if user_rt.get("vector_incompatible"):
                user_rt["last_error"] = VECTOR_INCOMPATIBLE_MESSAGE
                return 0
        else:
            if not self._initialized:
                return 0
            embed_model = self._embed_model
            collection = self._collection
            splitter_obj = self._splitter
            chunk_size_val = getattr(self, "_chunk_size", settings.RAG_CHUNK_SIZE)
            chunk_overlap_val = getattr(self, "_chunk_overlap", settings.RAG_CHUNK_OVERLAP)
            expected_dimension = self._expected_embedding_dimension
            if embed_model is None:
                logger.info("RAG 索引跳过资料 id=%s：未配置 embedding API Key", material_id)
                return 0
            if self._vector_incompatible:
                # Embedding calls would be wasted until the collection is reset.
                self._last_error = VECTOR_INCOMPATIBLE_MESSAGE
                return 0

        # 先删除当前用户该资料的旧 chunk，避免误删其他用户同 id/历史数据
        await self.remove_material(material_id, user_id=user_id)

        def _build_index_payload(active_embed_model):
            splitter = splitter_obj or TextChunkSplitter(
                chunk_size=chunk_size_val,
                chunk_overlap=chunk_overlap_val,
            )
            documents = splitter.split_text(content)
            if not documents:
                return documents, [], [], []

            embed_batch = active_embed_model.get_text_embedding_batch
            try:
                parameters = inspect.signature(embed_batch).parameters
                accepts_progress = "on_progress" in parameters or any(
                    param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters.values()
                )
            except (TypeError, ValueError):
                accepts_progress = False
            # Do not catch TypeError from inside a provider and repeat a potentially
            # billable batch. Inspect support before the first call instead.
            embeddings = (
                embed_batch(documents, on_progress=on_progress)
                if on_progress is not None and accepts_progress
                else embed_batch(documents)
            )

            ids = [f"mat{material_id}_chunk{i}" for i in range(len(documents))]
            metadatas = [
                {
                    "material_id": str(material_id),
                    "title": title,
                    "file_type": file_type or "",
                    "chunk_index": i,
                    "user_id": str(user_id or 0),
                }
                for i in range(len(documents))
            ]
            return documents, embeddings, ids, metadatas

        def _write_index(target_collection, documents, embeddings, ids, metadatas):
            target_collection.add(
                ids=ids,
                documents=documents,
                metadatas=metadatas,
                embeddings=embeddings,
            )
            return len(documents)

        def _index_with(active_embed_model, target_collection, target_dimension=None):
            documents, embeddings, ids, metadatas = _build_index_payload(active_embed_model)
            if target_dimension is not None and any(
                not vector_matches_dimension(vector, target_dimension) for vector in embeddings
            ):
                raise BackupEmbeddingDimensionMismatch(
                    "Embedding batch contains a vector with an unexpected dimension"
                )
            return _write_index(target_collection, documents, embeddings, ids, metadatas)

        async def _run_index(active_embed_model, target_collection, target_dimension=None):
            # Keep the caller's mutation lock until the worker is done; otherwise
            # a cancellation can let a subsequent delete/reindex be overwritten
            # by this stale thread.
            index_task = asyncio.create_task(
                asyncio.to_thread(_index_with, active_embed_model, target_collection, target_dimension)
            )
            try:
                return await asyncio.shield(index_task)
            except asyncio.CancelledError:
                await asyncio.gather(index_task, return_exceptions=True)
                raise

        try:
            count = await _run_index(embed_model, collection, expected_dimension)
            mode = "rag"
        except Exception as primary_exc:
            backup_model = user_rt.get("backup_embed_model") if user_rt is not None else None
            backup_collection = user_rt.get("backup_collection") if user_rt is not None else None
            backup_dimension = user_rt.get("backup_dimension") if user_rt is not None else None
            if not is_retryable_embedding_error(primary_exc):
                err_msg = safe_exception_summary(primary_exc)
                if user_rt is not None:
                    user_rt["last_error"] = err_msg
                else:
                    self._last_error = err_msg
                return 0
            if backup_model is None or backup_collection is None or backup_dimension is None:
                if self._looks_like_dimension_mismatch(primary_exc):
                    if user_rt is not None:
                        user_rt["vector_incompatible"] = True
                        user_rt["last_error"] = VECTOR_INCOMPATIBLE_MESSAGE
                        self._set_retrieval_status(
                            {"ok": False, "mode": "fallback", "message": VECTOR_INCOMPATIBLE_MESSAGE},
                            user_id,
                        )
                        return 0
                    self.mark_vector_incompatible(primary_exc, user_id=user_id)
                    return 0
                err_msg = safe_exception_summary(primary_exc)
                if user_rt is not None:
                    user_rt["last_error"] = err_msg
                else:
                    self._last_error = err_msg
                logger.warning("资料 '%s' (id=%d) 索引失败，已跳过向量索引: %s", title, material_id, err_msg)
                return 0
            try:
                count = await _run_index(backup_model, backup_collection, backup_dimension)
                mode = "backup"
            except Exception as backup_exc:
                err_msg = safe_exception_summary(backup_exc)
                if user_rt is not None:
                    user_rt["last_error"] = (
                        "备用 Embedding 维度不匹配，已拒绝写入备用索引"
                        if isinstance(backup_exc, BackupEmbeddingDimensionMismatch)
                        else err_msg
                    )
                else:
                    self._last_error = err_msg
                logger.warning("资料 '%s' (id=%d) 索引失败，已跳过向量索引: %s", title, material_id, err_msg)
                return 0
        if count <= 0:
            return 0
        if user_rt is not None:
            user_rt["last_error"] = ""
        else:
            self._last_error = ""
        self._set_retrieval_status(
            {"ok": True, "mode": mode, "message": f"资料 '{title}' 已索引 {count} 个片段，尚未检索"},
            user_id,
        )
        logger.info("资料 '%s' (id=%d) 索引完成，共 %d 个 chunk (mode=%s)", title, material_id, count, mode)
        return count

    # ------------------------------------------------------------------
    # 删除
    # ------------------------------------------------------------------

    async def remove_material(self, material_id: int, user_id: Optional[int] = None) -> None:
        """删除指定资料的 chunk；传入 user_id 时仅删除该用户的数据。"""
        user_rt = await self._ensure_user_runtime(int(user_id)) if user_id is not None else None
        if user_rt is not None:
            collection = user_rt["collection"]
        else:
            if not self._initialized:
                return
            collection = self._collection

        def _remove():
            filters = [{"material_id": str(material_id)}]
            if user_id is not None:
                filters.append({"user_id": str(user_id)})
            where_filter = {"$and": filters} if len(filters) > 1 else filters[0]
            collection.delete(where=where_filter)

        try:
            await asyncio.to_thread(_remove)
        except Exception as exc:
            err_msg = safe_exception_summary(exc)
            if user_rt is not None:
                user_rt["last_error"] = err_msg
            else:
                self._last_error = err_msg
            self._set_retrieval_status(
                {"ok": False, "mode": "fallback", "message": f"删除资料向量失败，已回退到关键词检索: {err_msg}"},
                user_id,
            )
            logger.warning("删除资料 chunk 失败 (material_id=%s): %s", material_id, err_msg)
            raise

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------

    async def retrieve(
        self,
        query: str,
        top_k: Optional[int] = None,
        material_ids: Optional[List[int]] = None,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """语义检索，返回 [{text, score, material_id, material_title}]。

        项目范围需由调用方在 SQL 中解析成 ``material_ids``。
        """
        from app.services.rag_provider_consent import rag_embedding_user_allowed
        if not rag_embedding_user_allowed(user_id):
            self._set_retrieval_status({"ok": False, "mode": "fallback", "message": "该账号尚未启用外部 Embedding"}, user_id)
            return []

        user_rt = await self._ensure_user_runtime(int(user_id)) if user_id is not None else None
        # Compatibility seam: unit callers may inject the initialized global
        # runtime without a per-user settings file. A real per-user runtime
        # still always takes precedence.
        if user_rt is None and user_id is not None and self._initialized:
            user_rt = {
                "embed_model": self._embed_model,
                "collection": self._collection,
                "top_k": getattr(self, "_top_k", settings.RAG_TOP_K),
                "similarity_threshold": getattr(self, "_similarity_threshold", settings.RAG_SIMILARITY_THRESHOLD),
                "backup_embed_model": None,
                "backup_collection": None,
                "backup_dimension": None,
                "embedding_dimension": self._expected_embedding_dimension,
                "vector_incompatible": False,
                "compatibility_runtime": True,
            }
        if user_rt is not None:
            k = top_k or user_rt.get("top_k", settings.RAG_TOP_K)
            threshold = user_rt.get("similarity_threshold", settings.RAG_SIMILARITY_THRESHOLD)
            embed_model = user_rt["embed_model"]
            collection = user_rt["collection"]
            expected_dimension = user_rt.get("embedding_dimension")
            if embed_model is None:
                self._set_retrieval_status({"ok": False, "mode": "fallback", "message": "未配置 embedding API Key，已回退到普通资料上下文"}, user_id)
                return []
            if user_rt.get("vector_incompatible") or (
                user_rt.get("compatibility_runtime") and self._vector_incompatible
            ):
                self._set_retrieval_status({"ok": False, "mode": "fallback", "message": VECTOR_INCOMPATIBLE_MESSAGE}, user_id)
                return []
        else:
            if not self._initialized:
                self._set_retrieval_status({"ok": False, "mode": "fallback", "message": "RAG 服务未初始化，已回退到普通资料上下文"}, user_id)
                return []

            k = top_k or getattr(self, '_top_k', settings.RAG_TOP_K)
            threshold = getattr(self, '_similarity_threshold', settings.RAG_SIMILARITY_THRESHOLD)
            embed_model = self._embed_model
            collection = self._collection
            expected_dimension = self._expected_embedding_dimension

            if embed_model is None:
                logger.info("RAG 检索跳过：未配置 embedding API Key")
                self._set_retrieval_status({"ok": False, "mode": "fallback", "message": "未配置 embedding API Key，已回退到普通资料上下文"}, user_id)
                return []
            if self._vector_incompatible:
                self._set_retrieval_status({"ok": False, "mode": "fallback", "message": VECTOR_INCOMPATIBLE_MESSAGE}, user_id)
                return []

        def _retrieve(active_embed_model, target_collection, target_dimension=None):
            query_embedding = active_embed_model.get_text_embedding(query)
            if target_dimension is not None and not vector_matches_dimension(query_embedding, target_dimension):
                raise BackupEmbeddingDimensionMismatch(
                    f"Embedding dimension {len(query_embedding)} does not match expected "
                    f"dimension {target_dimension}"
                )

            filters = []
            if user_id is not None:
                filters.append({"user_id": str(user_id)})
            if material_ids:
                str_ids = [str(mid) for mid in material_ids]
                if len(str_ids) == 1:
                    filters.append({"material_id": str_ids[0]})
                else:
                    filters.append({"material_id": {"$in": str_ids}})

            if len(filters) > 1:
                where_filter = {"$and": filters}
            elif filters:
                where_filter = filters[0]
            else:
                where_filter = None

            # Indexes written before single-copy vectors hold one copy of each
            # chunk per project; oversample so duplicates cannot crowd out top-k.
            results = target_collection.query(
                query_embeddings=[query_embedding],
                n_results=k * 4,
                where=where_filter,
                include=["documents", "metadatas", "distances"],
            )

            items = []
            seen_chunks = set()
            if results and results["documents"] and results["documents"][0]:
                docs = results["documents"][0]
                metas = results["metadatas"][0] if results["metadatas"] else [{}] * len(docs)
                dists = results["distances"][0] if results["distances"] else [1.0] * len(docs)

                for doc, meta, dist in zip(docs, metas, dists):
                    # ChromaDB cosine distance: 0 = identical, 2 = opposite
                    score = 1.0 - dist / 2.0
                    if score < threshold:
                        continue
                    chunk_key = (meta.get("material_id"), meta.get("chunk_index"), doc)
                    if chunk_key in seen_chunks:
                        continue
                    seen_chunks.add(chunk_key)
                    items.append({
                        "text": doc,
                        "score": round(score, 4),
                        "material_id": int(meta.get("material_id", 0)),
                        "material_title": meta.get("title", ""),
                    })
                    if len(items) >= k:
                        break
            return items

        async def _run_retrieval(active_embed_model, target_collection, target_dimension=None):
            return await asyncio.to_thread(
                _retrieve,
                active_embed_model,
                target_collection,
                target_dimension,
            )

        try:
            try:
                items = await _run_retrieval(embed_model, collection, expected_dimension)
                mode = "rag"
            except Exception as primary_exc:
                backup_model = user_rt.get("backup_embed_model") if user_rt is not None else None
                backup_collection = user_rt.get("backup_collection") if user_rt is not None else None
                backup_dimension = user_rt.get("backup_dimension") if user_rt is not None else None
                if not is_retryable_embedding_error(primary_exc):
                    raise
                if backup_model is None or backup_collection is None or backup_dimension is None:
                    raise primary_exc
                items = await _run_retrieval(backup_model, backup_collection, backup_dimension)
                mode = "backup"

            if user_rt is not None:
                user_rt["last_error"] = ""
            else:
                self._last_error = ""
            if items:
                self._set_retrieval_status({"ok": True, "mode": mode, "message": f"RAG 检索命中 {len(items)} 个片段"}, user_id)
            else:
                self._set_retrieval_status({"ok": False, "mode": "fallback", "message": "RAG 未命中相关片段，已回退到普通资料上下文"}, user_id)
            return items
        except Exception as exc:
            if self._looks_like_dimension_mismatch(exc):
                if user_rt is not None:
                    if not user_rt.get("compatibility_runtime"):
                        user_rt["vector_incompatible"] = True
                    self.mark_vector_incompatible(exc, user_id=user_id)
                    return []
                self.mark_vector_incompatible(exc, user_id=user_id)
                return []
            err_msg = safe_exception_summary(exc)
            if user_rt is not None:
                user_rt["last_error"] = err_msg
            else:
                self._last_error = err_msg
            self._set_retrieval_status({"ok": False, "mode": "fallback", "message": f"RAG 检索失败，已回退到普通资料上下文: {err_msg}"}, user_id)
            logger.warning("RAG 检索失败，已返回空结果: %s", err_msg)
            return []

    async def retrieve_for_material(
        self,
        query: str,
        material_id: int,
        top_k: int = 8,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """针对单份资料的检索。"""
        return await self.retrieve(query, top_k=top_k, material_ids=[material_id], user_id=user_id)

    # ------------------------------------------------------------------
    # 状态 / 统计
    # ------------------------------------------------------------------

    async def get_status(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        """返回 RAG 服务健康信息；支持按 user_id 隔离展示该用户独立 Embedding 状态。"""
        retrieval_status = self._get_retrieval_status(user_id)

        user_rt = await self._ensure_user_runtime(int(user_id)) if user_id is not None else None
        if user_rt is not None:
            last_err = user_rt.get("last_error", "")
            retrieval_status = self._get_retrieval_status(user_id)
            # A user runtime is valid only after its explicit per-user config
            # has been initialized through reinitialize/ensure. Keep the
            # status truthful when Chroma is merely being inspected.
            initialized = bool(user_rt.get("initialized", False))
            diagnostic = (
                safe_error_diagnostic(last_err, code="rag.operation_failed")
                if last_err
                else None
            )
            collection = user_rt.get("collection")
            total = await asyncio.to_thread(collection.count) if collection is not None else 0
            embed_ok = user_rt.get("embed_model") is not None
            incompatible = bool(user_rt.get("vector_incompatible"))
            return {
                "enabled": settings.RAG_ENABLED,
                "initialized": initialized or bool(user_rt.get("initialized")),
                "total_chunks": total,
                "embedding_model": user_rt.get("model") or settings.RAG_EMBEDDING_MODEL,
                "chunk_size": user_rt.get("chunk_size", settings.RAG_CHUNK_SIZE),
                "chunk_overlap": user_rt.get("chunk_overlap", settings.RAG_CHUNK_OVERLAP),
                "top_k": user_rt.get("top_k", settings.RAG_TOP_K),
                "similarity_threshold": user_rt.get("similarity_threshold", settings.RAG_SIMILARITY_THRESHOLD),
                "embedding_enabled": embed_ok,
                "auto_vectorize": bool(user_rt.get("auto_vectorize", True)),
                "last_error": diagnostic.summary if diagnostic else "",
                "last_error_code": diagnostic.code if diagnostic else None,
                "last_error_fingerprint": diagnostic.fingerprint if diagnostic else None,
                "last_retrieval_status": retrieval_status,
                "vector_incompatible": incompatible,
                "fallback_active": (
                    retrieval_status.get("mode") == "fallback"
                    or not embed_ok
                    or incompatible
                ),
                "message": (
                    "未配置 embedding API Key，将使用普通资料上下文 fallback"
                    if not embed_ok
                    else VECTOR_INCOMPATIBLE_MESSAGE if incompatible
                    else "RAG 服务运行正常" if not last_err
                    else f"RAG embedding 最近一次调用失败: {last_err}"
                ),
            }

        if user_id is not None and _is_public_deployment():
            from app.services.rag_provider_consent import rag_embedding_user_allowed
            if not rag_embedding_user_allowed(user_id):
                return {
                    "enabled": settings.RAG_ENABLED,
                    "initialized": False,
                    "total_chunks": 0,
                    "embedding_model": settings.RAG_EMBEDDING_MODEL,
                    "chunk_size": settings.RAG_CHUNK_SIZE,
                    "chunk_overlap": settings.RAG_CHUNK_OVERLAP,
                    "top_k": settings.RAG_TOP_K,
                    "similarity_threshold": settings.RAG_SIMILARITY_THRESHOLD,
                    "embedding_enabled": False,
                    "auto_vectorize": True,
                    "last_error": "",
                    "last_error_code": None,
                    "last_error_fingerprint": None,
                    "last_retrieval_status": retrieval_status,
                    "vector_incompatible": False,
                    "fallback_active": True,
                    "message": "未配置个人 Embedding API Key，将使用关键词检索 fallback。",
                }

        diagnostic = (
            safe_error_diagnostic(
                self._last_error,
                code="rag.operation_failed",
            )
            if self._last_error
            else None
        )
        if not self._initialized:
            return {
                "enabled": settings.RAG_ENABLED,
                "initialized": False,
                "total_chunks": 0,
                "embedding_enabled": False,
                "auto_vectorize": self.is_auto_vectorize_enabled(),
                "last_error": diagnostic.summary if diagnostic else "",
                "last_error_code": diagnostic.code if diagnostic else None,
                "last_error_fingerprint": diagnostic.fingerprint if diagnostic else None,
                "last_retrieval_status": retrieval_status,
                "fallback_active": retrieval_status.get("mode") == "fallback",
                "message": "RAG 服务未初始化，将使用普通资料上下文 fallback",
            }

        def _status():
            count = self._collection.count()
            return count

        total = await asyncio.to_thread(_status)
        retrieval_status = self._get_retrieval_status(user_id)
        return {
            "enabled": settings.RAG_ENABLED,
            "initialized": True,
            "total_chunks": total,
            "embedding_model": self._current_model or settings.RAG_EMBEDDING_MODEL,
            "chunk_size": getattr(self, '_chunk_size', settings.RAG_CHUNK_SIZE),
            "chunk_overlap": getattr(self, '_chunk_overlap', settings.RAG_CHUNK_OVERLAP),
            "top_k": getattr(self, '_top_k', settings.RAG_TOP_K),
            "similarity_threshold": getattr(self, '_similarity_threshold', settings.RAG_SIMILARITY_THRESHOLD),
            "embedding_enabled": self._embed_model is not None,
            "auto_vectorize": self.is_auto_vectorize_enabled(),
            "last_error": diagnostic.summary if diagnostic else "",
            "last_error_code": diagnostic.code if diagnostic else None,
            "last_error_fingerprint": diagnostic.fingerprint if diagnostic else None,
            "last_retrieval_status": retrieval_status,
            "vector_incompatible": self._vector_incompatible,
            "fallback_active": (
                retrieval_status.get("mode") == "fallback"
                or self._embed_model is None
                or self._vector_incompatible
            ),
            "message": (
                "未配置 embedding API Key，将使用普通资料上下文 fallback"
                if self._embed_model is None
                else VECTOR_INCOMPATIBLE_MESSAGE if self._vector_incompatible
                else "RAG 服务运行正常" if not self._last_error
                else f"RAG embedding 最近一次调用失败: {self._last_error}"
            ),
        }

    async def get_material_chunk_count(self, material_id: int) -> int:
        """返回某份资料的 chunk 数。"""
        if not self._initialized:
            return 0

        def _count():
            try:
                results = self._collection.get(
                    where={"material_id": str(material_id)},
                    include=[],
                )
                return len(results["ids"]) if results and results["ids"] else 0
            except Exception as e:
                logger.warning(
                    "获取资料 chunk 数量失败 (material_id=%s): %s",
                    material_id,
                    safe_exception_summary(e),
                )
                return 0

        return await asyncio.to_thread(_count)


# ------------------------------------------------------------------
# 单例
# ------------------------------------------------------------------

_rag_instance: Optional[RAGService] = None


def get_rag_service() -> RAGService:
    """获取 RAG 服务单例。"""
    global _rag_instance
    if _rag_instance is None:
        _rag_instance = RAGService()
    return _rag_instance
