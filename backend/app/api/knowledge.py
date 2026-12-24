import io
import re

from fastapi import APIRouter, Form, HTTPException, Response, UploadFile
from sqlalchemy import select

from ..agents.background import DOCUMENT_KINDS, outline
from ..config import get_settings
from ..deps import CtxDep, ManagerCtx, limit
from ..models import Chunk, Document, DocumentFile, EvalCase, EvalRun, KnowledgeGap
from ..services import metrics, vectors
from ..services.ingest.fetch import check_url
from ..services.ingest.parsers import PARSERS, extension, parse_markdown
from ..services.ingest.pipeline import add_verified_answer, queue_document
from ..services.jobs import enqueue
from ..services.search import best_score, search_documents
from .crm import Limit, check_links, fetch, page
from .schemas import AnswerIn, DocumentOut, DocumentPatch, EvalCaseIn, GenerateIn, UrlIn

router = APIRouter()


@router.get("/documents")
async def list_documents(ctx: CtxDep, limit: Limit = 100, cursor: str | None = None):
    rows, following = await page(ctx, select(Document), Document, limit, cursor)
    return {"items": [DocumentOut.model_validate(r[0]) for r in rows], "next": following,
            "kinds": [{"key": k, "label": v[0]} for k, v in DOCUMENT_KINDS.items()],
            "formats": sorted(PARSERS), "max_mb": get_settings().max_upload_mb}  # fmt: skip


async def _read(file: UploadFile) -> tuple[str, bytes]:
    name = re.sub(r"[\x00-\x1f/\\]", "_", file.filename or "file")[-255:]
    if extension(name) not in PARSERS:
        raise HTTPException(415, f"This file type is not supported. Use: {', '.join(sorted(PARSERS))}")
    cap = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(cap + 1)
    if len(data) > cap:
        raise HTTPException(413, f"Files can be up to {get_settings().max_upload_mb} MB")
    if not data:
        raise HTTPException(422, "This file is empty")
    return name, data


@router.post("/documents/upload", response_model=DocumentOut, status_code=202)
async def upload(file: UploadFile, ctx: ManagerCtx, visibility: str = Form("internal", pattern="^(internal|customer)$")):
    name, data = await _read(file)
    doc = Document(title=name.rsplit(".", 1)[0][:240], source="upload", filename=name, mime=file.content_type,
                   visibility=visibility)  # fmt: skip
    ctx.db.add(doc)
    await ctx.db.flush()
    ctx.db.add(DocumentFile(document_id=doc.id, data=data))
    await queue_document(ctx.db, doc)
    await ctx.db.commit()
    return doc


@router.put("/documents/{document_id}/file", response_model=DocumentOut, status_code=202)
async def replace_file(document_id: str, file: UploadFile, ctx: ManagerCtx):
    """Upload a newer version. Only the parts that changed are embedded again."""
    doc = await fetch(ctx, Document, document_id, "Document")
    if doc.source != "upload":
        raise HTTPException(409, "Only uploaded documents can be replaced with a file")
    name, data = await _read(file)
    stored = await ctx.db.scalar(select(DocumentFile).where(DocumentFile.document_id == document_id))
    stored.data, doc.filename, doc.mime = data, name, file.content_type
    await queue_document(ctx.db, doc)
    await ctx.db.commit()
    return doc


@router.post("/documents/url", response_model=DocumentOut, status_code=202)
async def add_url(body: UrlIn, ctx: ManagerCtx):
    url = check_url(body.url)
    doc = Document(title=body.title or re.sub(r"^https?://(www\.)?", "", url)[:240], source="url", source_url=url,
                   sync_hours=body.sync_hours, visibility=body.visibility)  # fmt: skip
    ctx.db.add(doc)
    await ctx.db.flush()
    await queue_document(ctx.db, doc)
    await ctx.db.commit()
    return doc


@router.post("/documents/generate", response_model=DocumentOut, status_code=202)
async def generate(body: GenerateIn, ctx: CtxDep):
    if body.kind not in DOCUMENT_KINDS:
        raise HTTPException(422, "Unknown document type")
    await limit(f"generate:{ctx.org.id}", 60, 3600)
    await check_links(ctx, body.model_dump())
    doc = Document(title=body.title, source="generated", status="processing")
    ctx.db.add(doc)
    await ctx.db.flush()
    if get_settings().ai_enabled:
        await enqueue(ctx.db, "write_document", ctx.org.id, {**body.model_dump(), "document_id": doc.id}, max_attempts=2)
    else:
        doc.status = "draft"
        doc.content = outline(ctx.org, body.kind, body.title, body.instructions)
        doc.error = "No AI model is configured, so this is an outline for you to complete."
    await ctx.db.commit()
    return doc


@router.get("/documents/{document_id}")
async def get_document(document_id: str, ctx: CtxDep):
    doc = await fetch(ctx, Document, document_id, "Document")
    chunks = (await ctx.db.scalars(select(Chunk).where(Chunk.document_id == document_id)
                                   .order_by(Chunk.ordinal).limit(200))).all()  # fmt: skip
    return {"document": DocumentOut.model_validate(doc), "content": (doc.content or "")[:300_000],
            "chunks": [{"kind": c.kind, "heading": c.heading, "page": c.page, "text": c.text} for c in chunks]}  # fmt: skip


@router.patch("/documents/{document_id}", response_model=DocumentOut)
async def update_document(document_id: str, body: DocumentPatch, ctx: CtxDep):
    doc = await fetch(ctx, Document, document_id, "Document")
    data = body.model_dump(exclude_unset=True)
    if not ctx.can("manager") and doc.status != "draft":
        raise HTTPException(403, "This needs the manager role")
    if "visibility" in data and not ctx.can("manager"):
        raise HTTPException(403, "Only a manager can share a document with customers")
    if "content" in data:
        if doc.source not in {"generated", "answer"}:
            raise HTTPException(409, "Edit the original file and upload it again")
        doc.content = data["content"] or ""
        if doc.status != "draft":
            await queue_document(ctx.db, doc)
    if data.get("title"):
        doc.title = data["title"]
    if "sync_hours" in data:
        if doc.source != "url":
            raise HTTPException(409, "Only website sources refresh on a schedule")
        doc.sync_hours = data["sync_hours"]
        if doc.sync_hours:
            await queue_document(ctx.db, doc)
        else:
            doc.next_sync_at = None
    changed = data.get("visibility") and data["visibility"] != doc.visibility
    if changed:
        doc.visibility = data["visibility"]
        ctx.audit("document.visibility", "document", doc.id, visibility=doc.visibility)
    await ctx.db.commit()
    if changed and doc.version:
        await vectors.set_visibility(ctx.org.id, doc.id, doc.visibility)
    return doc


@router.post("/documents/{document_id}/publish", response_model=DocumentOut, status_code=202)
async def publish(document_id: str, ctx: ManagerCtx):
    """Make a draft searchable, or refresh a document now."""
    doc = await fetch(ctx, Document, document_id, "Document")
    if doc.status == "processing" and doc.source == "generated" and not doc.version:
        raise HTTPException(409, "This document is still being written")
    await queue_document(ctx.db, doc)
    await ctx.db.commit()
    return doc


@router.get("/documents/{document_id}/download")
async def download(document_id: str, ctx: CtxDep, format: str = "docx"):
    doc = await fetch(ctx, Document, document_id, "Document")
    if format == "original":
        stored = await ctx.db.scalar(select(DocumentFile).where(DocumentFile.document_id == document_id))
        if stored is None:
            raise HTTPException(404, "There is no original file")
        data, ext = stored.data, extension(doc.filename)
    else:
        data, ext = _docx(doc.content or ""), "docx"
    # Always an attachment: an uploaded HTML file must never run on our origin.
    return Response(data, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="document.{ext}"', "X-Content-Type-Options": "nosniff"})  # fmt: skip


def _docx(markdown: str) -> bytes:
    import docx

    out = docx.Document()

    def rich(paragraph, text):
        for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
            if part:
                paragraph.add_run(part).bold = bool(i % 2)

    for block in parse_markdown(markdown):
        if block.kind == "heading":
            out.add_heading(block.text.replace("**", ""), min(block.level, 4))
        elif block.kind == "table":
            rows = [[c.strip() for c in re.split(r"(?<!\\)\|", ln.strip().strip("|"))] for ln in block.text.split("\n")]
            rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            width = max(map(len, rows))
            table = out.add_table(len(rows), width, style="Table Grid")
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    rich(table.cell(r, c).paragraphs[0], value)
        else:
            for line in block.text.split("\n"):
                if line.strip() == "---":
                    continue
                m = re.match(r"^\s*(?:([-*+])|(\d+)[.)])\s+(.*)", line)
                style = "List Bullet" if m and m[1] else "List Number" if m else None
                rich(out.add_paragraph(style=style), m[3] if m else line.lstrip("> "))
    buffer = io.BytesIO()
    out.save(buffer)
    return buffer.getvalue()


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: str, ctx: ManagerCtx):
    doc = await fetch(ctx, Document, document_id, "Document")
    ctx.audit("document.deleted", "document", doc.id, title=doc.title)
    await ctx.db.delete(doc)
    await enqueue(ctx.db, "forget_document", ctx.org.id, {"document_id": document_id})
    await ctx.db.commit()


@router.get("/search")
async def search(q: str, ctx: CtxDep):
    hits = await search_documents(ctx.db, q, limit=8)
    return {"results": [{**h.citation(n), "score": round(h.score, 3), "verified": h.verified}
                        for n, h in enumerate(hits, 1)],
            "weak": best_score(hits) < 0}  # fmt: skip


# --- Measure and correct


@router.get("/knowledge/gaps")
async def gaps(ctx: CtxDep):
    rows = (await ctx.db.scalars(select(KnowledgeGap).where(KnowledgeGap.status == "open")
                                 .order_by(KnowledgeGap.count.desc(), KnowledgeGap.id.desc()).limit(50))).all()  # fmt: skip
    return {"items": [{"id": g.id, "question": g.question, "count": g.count, "score": g.score} for g in rows]}


@router.post("/knowledge/gaps/{gap_id}/dismiss", status_code=204)
async def dismiss_gap(gap_id: str, ctx: ManagerCtx):
    (await fetch(ctx, KnowledgeGap, gap_id, "Question")).status = "dismissed"
    await ctx.db.commit()


@router.post("/knowledge/answers", response_model=DocumentOut, status_code=202)
async def add_answer(body: AnswerIn, ctx: ManagerCtx):
    doc = await add_verified_answer(ctx.db, body.question, body.answer, body.visibility)
    ctx.db.add(EvalCase(question=body.question, document_id=doc.id))  # it must keep working from now on
    ctx.audit("knowledge.answer_added", "document", doc.id)
    await ctx.db.commit()
    return doc


@router.get("/evals")
async def evals(ctx: CtxDep):
    cases = (await ctx.db.execute(select(EvalCase, Document.title).outerjoin(Document, Document.id == EvalCase.document_id)
                                  .order_by(EvalCase.id.desc()).limit(200))).all()  # fmt: skip
    runs = (await ctx.db.scalars(select(EvalRun).order_by(EvalRun.id.desc()).limit(20))).all()
    return {"cases": [{"id": c.id, "question": c.question, "document": t, "must_contain": c.must_contain} for c, t in cases],
            "runs": [{"id": r.id, "at": r.created_at, "cases": r.cases, "hit_at_1": r.hit_at_1, "hit_at_5": r.hit_at_5,
                      "mrr": r.mrr, "results": r.results if n == 0 else []} for n, r in enumerate(runs)]}  # fmt: skip


@router.post("/evals/cases", status_code=201)
async def add_case(body: EvalCaseIn, ctx: ManagerCtx):
    if not body.document_id and not body.must_contain:
        raise HTTPException(422, "Choose the expected document or the text the answer must contain")
    if body.document_id:
        await fetch(ctx, Document, body.document_id, "Document")
    case = EvalCase(**body.model_dump())
    ctx.db.add(case)
    await ctx.db.commit()
    return {"id": case.id}


@router.delete("/evals/cases/{case_id}", status_code=204)
async def delete_case(case_id: str, ctx: ManagerCtx):
    await ctx.db.delete(await fetch(ctx, EvalCase, case_id, "Test question"))
    await ctx.db.commit()


@router.post("/evals/run", status_code=201)
async def run_evals(ctx: ManagerCtx):
    await limit(f"eval:{ctx.org.id}", 20, 3600)
    run = await metrics.run_eval(ctx.db)
    if run is None:
        raise HTTPException(409, "Add at least one test question first")
    await ctx.db.commit()
    return {"hit_at_1": run.hit_at_1, "hit_at_5": run.hit_at_5, "mrr": run.mrr, "cases": run.cases,
            "results": run.results}  # fmt: skip
