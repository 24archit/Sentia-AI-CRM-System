from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Chunk, Document, KnowledgeGap
from . import vectors
from .ingest.pipeline import question_key


@dataclass
class Hit:
    document_id: str
    title: str
    heading: str | None
    page: int | None
    text: str
    score: float  # how far above (or below) "our documents cover this"
    verified: bool

    def citation(self, number: int) -> dict:
        return {"n": number, "document_id": self.document_id, "title": self.title,
                "heading": self.heading, "page": self.page, "snippet": self.text[:280]}  # fmt: skip


async def search_documents(
    db: AsyncSession, query: str, *, limit: int = 6, customer_only: bool = False
) -> list[Hit]:
    query = query.strip()[:1000]
    if not query:
        return []
    org_id = db.info["org_id"]
    equals = {"kind": "chunk", **({"visibility": "customer"} if customer_only else {})}
    s = get_settings()
    found = await vectors.search(org_id, query, max(limit * 2, s.rerank_candidates), **equals)
    if not found:
        return []
    stmt = (
        select(Chunk, Document.title, Document.source)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_([f[0] for f in found]))
    )
    if customer_only:  # the database, not the index, has the final say on what may leave
        stmt = stmt.where(Document.visibility == "customer")
    rows = {c.id: (c, title, source) for c, title, source in (await db.execute(stmt)).all()}
    found = [f for f in found if f[0] in rows]
    careful = await vectors.rerank(
        query, [f"{t} > {c.heading or ''}\n{c.text}" for c, t, _ in (rows[f[0]] for f in found)])  # fmt: skip
    ranked = []
    for n, (chunk_id, fused, cosine) in enumerate(found):
        chunk, title, source = rows[chunk_id]
        verified = source == "answer"  # a person's own correction wins a close call
        if careful:
            order, margin = careful[n] + 1.5 * verified, careful[n] - s.rerank_threshold
        else:
            order, margin = fused * (1.3 if verified else 1.0), cosine - s.weak_match_threshold
        ranked.append((order, Hit(
            chunk.document_id, title, chunk.heading, chunk.page, chunk.text, margin, verified)))  # fmt: skip
    ranked.sort(key=lambda r: -r[0])
    return [h for _, h in ranked[:limit]]


def best_score(hits: list[Hit]) -> float:
    return max((h.score for h in hits), default=-1.0)


async def note_gap(db: AsyncSession, question: str, score: float) -> bool:
    """Remember questions the documents do not cover, so someone can answer them."""
    if score >= 0:
        return False
    key = question_key(question)
    gap = await db.scalar(select(KnowledgeGap).where(KnowledgeGap.question_hash == key))
    if gap:
        gap.count += 1
        gap.score = score
        if gap.status == "answered":
            gap.status = "open"
    else:
        db.add(KnowledgeGap(question=question[:1000], score=score, question_hash=key))
    return True
