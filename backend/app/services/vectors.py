"""Embeddings and the Qdrant collection shared by all tenants.

Dense vectors find meaning across languages; sparse BM25-style vectors find exact
words such as part numbers and names. Both are filtered by organisation inside
Qdrant, and results are read back through the tenant-scoped database session.
"""

import asyncio
import hashlib
import logging
import math
import threading
import unicodedata
from collections import Counter

from qdrant_client import AsyncQdrantClient, models

from ..config import get_settings

log = logging.getLogger("sentia.search")
DIM = 384
_client: AsyncQdrantClient | None = None
_client_lock = asyncio.Lock()


class E5Embedder:
    """multilingual-e5-small, 8-bit ONNX: about 120 MB, CPU only, 90+ languages."""

    def __init__(self):
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding
                from fastembed.common.model_description import ModelSource, PoolingType

                name = "Xenova/multilingual-e5-small"
                if name not in {m["model"] for m in TextEmbedding.list_supported_models()}:
                    TextEmbedding.add_custom_model(
                        model=name, pooling=PoolingType.MEAN, normalization=True,
                        sources=ModelSource(hf=name), dim=DIM,
                        model_file="onnx/model_quantized.onnx",
                    )  # fmt: skip
                self._model = TextEmbedding(name, cache_dir=get_settings().model_cache_dir)
        return self._model

    def __call__(self, texts: list[str], prefix: str) -> list[list[float]]:
        model = self._load()
        return [v.tolist() for v in model.embed([f"{prefix}: {t}" for t in texts], batch_size=16)]


class HashEmbedder:
    """Deterministic word-overlap vectors so tests need no model download."""

    def __call__(self, texts: list[str], prefix: str) -> list[list[float]]:
        out = []
        for text in texts:
            v = [0.0] * DIM
            for token in tokenize(text):
                v[int(hashlib.md5(token.encode()).hexdigest(), 16) % DIM] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


_embedders = {"e5": E5Embedder(), "hash": HashEmbedder()}


async def embed(texts: list[str], prefix: str = "passage") -> list[list[float]]:
    return await asyncio.to_thread(_embedders[get_settings().embedder], texts, prefix)


def tokenize(text: str) -> list[str]:
    # \w drops Indic vowel signs, which would cut Hindi or Tamil words apart.
    text = unicodedata.normalize("NFKC", text).lower()
    chars = [c if c.isalnum() or unicodedata.category(c) in {"Mn", "Mc"} else " " for c in text]
    return [t for t in "".join(chars).split() if len(t) > 1 or t.isdigit()]


def sparse(text: str, *, query: bool = False) -> models.SparseVector:
    counts = Counter(tokenize(text))
    weights: dict[int, float] = {}
    length = sum(counts.values())
    for token, n in counts.items():
        index = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=4).digest(), "big")
        # BM25 term saturation; Qdrant applies the inverse document frequency.
        weight = 1.0 if query else n * 2.2 / (n + 1.2 * (0.25 + 0.75 * length / 120))
        weights[index] = weights.get(index, 0) + weight
    return models.SparseVector(indices=list(weights), values=list(weights.values()))


async def client() -> AsyncQdrantClient:
    global _client
    async with _client_lock:
        if _client is None:
            s = get_settings()
            if s.qdrant_url:
                c = AsyncQdrantClient(url=s.qdrant_url, api_key=s.qdrant_api_key or None, timeout=30)
            elif s.qdrant_path == ":memory:":
                c = AsyncQdrantClient(":memory:")
            else:
                c = AsyncQdrantClient(path=s.qdrant_path)
            await _ensure_collection(c, s.qdrant_collection, bool(s.qdrant_url))
            _client = c
    return _client


async def _ensure_collection(c: AsyncQdrantClient, name: str, remote: bool):
    if await c.collection_exists(name):
        return
    try:
        await c.create_collection(
            name,
            vectors_config={"dense": models.VectorParams(
                size=DIM, distance=models.Distance.COSINE, on_disk=True)},
            sparse_vectors_config={"words": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )  # fmt: skip
    except Exception:
        if not await c.collection_exists(name):  # another replica may have created it
            raise
    if remote:
        await c.create_payload_index(name, "org_id", models.KeywordIndexParams(
            type=models.KeywordIndexType.KEYWORD, is_tenant=True))  # fmt: skip
        for field in ("kind", "document_id", "visibility"):
            await c.create_payload_index(name, field, models.PayloadSchemaType.KEYWORD)


async def close():
    global _client
    if _client is not None:
        await _client.close()
        _client = None


def _uuid(hex_id: str) -> str:
    return f"{hex_id[:8]}-{hex_id[8:12]}-{hex_id[12:16]}-{hex_id[16:20]}-{hex_id[20:]}"


def _where(org_id: str, **equals) -> models.Filter:
    return models.Filter(must=[
        models.FieldCondition(key=k, match=models.MatchValue(value=v))
        for k, v in {"org_id": org_id, **equals}.items()
    ])  # fmt: skip


async def upsert(org_id: str, items: list[tuple[str, str, dict]]) -> None:
    """items: (id, text, payload)."""
    c = await client()
    for start in range(0, len(items), 64):
        batch = items[start : start + 64]
        vectors = await embed([t for _, t, _ in batch])
        await c.upsert(get_settings().qdrant_collection, points=[
            models.PointStruct(id=_uuid(i), vector={"dense": v, "words": sparse(t)},
                               payload={**payload, "org_id": org_id})
            for (i, t, payload), v in zip(batch, vectors, strict=True)
        ])  # fmt: skip


async def delete(org_id: str, ids: list[str] | None = None, **equals) -> None:
    where = _where(org_id, **equals)
    if ids is not None:
        if not ids:
            return
        where.must.append(models.HasIdCondition(has_id=[_uuid(i) for i in ids]))
    c = await client()
    await c.delete(get_settings().qdrant_collection, points_selector=models.FilterSelector(filter=where))


async def set_visibility(org_id: str, document_id: str, visibility: str) -> None:
    c = await client()
    await c.set_payload(get_settings().qdrant_collection, {"visibility": visibility},
                        points=_where(org_id, document_id=document_id))  # fmt: skip


# The smallest valid ONNX model (y = x), to test whether a GPU session starts.
_TINY_MODEL = bytes.fromhex(
    "08083a370a100a017812017922084964656e746974791201675a0f0a0178120a0a08080112040a020801620f"
    "0a0179120a0a08080112040a02080142040a001011"
)


def _cuda_works() -> bool:
    """Being listed is not enough: the CUDA libraries must also load."""
    import onnxruntime
    from onnxruntime.capi import _pybind_state as ort

    try:
        ort.set_default_logger_severity(4)
        with_cuda = "CUDAExecutionProvider" in onnxruntime.get_available_providers()
        tiny = _TINY_MODEL if with_cuda else None
        ok = bool(tiny) and "CUDAExecutionProvider" in onnxruntime.InferenceSession(
            tiny, providers=["CUDAExecutionProvider"]).get_providers()  # fmt: skip
    except Exception:
        ok = False
    finally:
        ort.set_default_logger_severity(2)
    if not ok:
        log.warning("GPU=true but CUDA could not be loaded; the reranker uses the CPU")
    return ok


class Reranker:
    """bge-reranker-v2-m3 reads the question and passage together, in 100+ languages."""

    MAX_WAITING = 6  # beyond this, answering from the first ranking beats queueing

    def __init__(self):
        self._model = None
        self._waiting = 0
        self._turn = asyncio.Lock()

    @staticmethod
    def _load():
        from fastembed.common.model_description import ModelSource
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        s = get_settings()
        import onnxruntime

        if s.gpu:
            onnxruntime.preload_dlls()
        if not s.gpu or not _cuda_works():
            return TextCrossEncoder("BAAI/bge-reranker-v2-m3-int8", cache_dir=s.model_cache_dir)
        # 8-bit weights are for CPUs; graphics cards want half precision.
        name = "sentia/bge-reranker-v2-m3-fp16"
        TextCrossEncoder.add_custom_model(
            model=name, sources=ModelSource(hf="onnx-community/bge-reranker-v2-m3-ONNX"),
            model_file="onnx/model_fp16.onnx")  # fmt: skip
        return TextCrossEncoder(name, cache_dir=s.model_cache_dir, providers=["CUDAExecutionProvider"])

    def _score(self, query: str, texts: list[str]) -> list[float]:
        if self._model is None:
            self._model = self._load()
        return [float(x) for x in self._model.rerank(query, texts, batch_size=8)]

    async def __call__(self, query: str, texts: list[str]) -> list[float] | None:
        if not get_settings().reranker or not texts or self._waiting >= self.MAX_WAITING:
            return None
        self._waiting += 1
        try:
            async with self._turn:  # one at a time: a single run already uses every core
                return await asyncio.to_thread(self._score, query, texts)
        except Exception:
            log.exception("reranker failed; using the first ranking")
            return None
        finally:
            self._waiting -= 1


rerank = Reranker()


async def warm_up() -> None:
    """Load the models before the first person searches."""
    try:
        if get_settings().embedder != "hash":
            await embed(["hello"], "query")
            await rerank("hello", ["hello"])
    except Exception:
        log.exception("could not load the search models yet; the next search will try again")


# Word matches break ties but meaning leads, which suits mixed Hindi and English best.
WORDS_WEIGHT = 0.3


async def search(org_id: str, text: str, limit: int, **equals) -> list[tuple[str, float, float]]:
    """Return (id, fused score, cosine) best first, fusing both rankings (RRF)."""
    c = await client()
    name, where = get_settings().qdrant_collection, _where(org_id, **equals)
    vector = (await embed([text], "query"))[0]
    dense, words = await asyncio.gather(
        c.query_points(name, query=vector, using="dense", query_filter=where, limit=limit * 4),
        c.query_points(name, query=sparse(text, query=True), using="words", query_filter=where,
                       limit=limit * 4),
    )  # fmt: skip
    fused: dict[str, float] = {}
    cosine = {str(p.id).replace("-", ""): p.score for p in dense.points}
    for ranking, weight in ((dense.points, 1.0), (words.points, WORDS_WEIGHT)):
        for rank, point in enumerate(ranking):
            key = str(point.id).replace("-", "")
            fused[key] = fused.get(key, 0) + weight / (60 + rank)
    best = sorted(fused.items(), key=lambda kv: -kv[1])[:limit]
    return [(i, score, cosine.get(i, 0.0)) for i, score in best]
