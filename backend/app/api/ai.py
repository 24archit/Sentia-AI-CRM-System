import asyncio
import json
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from ..agents import runtime
from ..agents.runtime import AiUnavailable
from ..agents.team import build_assistant
from ..agents.tools import Toolbox
from ..config import get_settings
from ..db import session_scope
from ..deps import CtxDep, ManagerCtx, limit
from ..models import AgentRun, Approval, ChatMessage, Conversation
from ..services import approvals, metrics
from ..services.ingest.pipeline import add_verified_answer
from ..services.jobs import enqueue
from ..services.search import best_score, note_gap, search_documents
from .crm import Limit, fetch, page
from .schemas import ApprovalOut, ApproveIn, ChatIn, RateIn

router = APIRouter()
log = logging.getLogger("sentia.chat")
HISTORY = 20
PING_SECONDS = 15


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


async def _own_conversation(ctx, conversation_id: str) -> Conversation:
    conversation = await fetch(ctx, Conversation, conversation_id, "Conversation")
    if conversation.user_id != ctx.user.id:
        raise HTTPException(404, "Conversation not found")
    return conversation


def _message(m: ChatMessage) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "status": m.status, "citations": m.citations,
            "steps": m.steps, "rating": m.rating}  # fmt: skip


@router.get("/conversations")
async def conversations(ctx: CtxDep, limit: Limit = 30, cursor: str | None = None):
    stmt = select(Conversation).where(Conversation.user_id == ctx.user.id)
    rows, following = await page(ctx, stmt, Conversation, limit, cursor)
    return {"items": [{"id": c.id, "title": c.title, "created_at": c.created_at} for (c,) in rows], "next": following}


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, ctx: CtxDep):
    await _own_conversation(ctx, conversation_id)
    rows = (await ctx.db.scalars(select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
                                 .order_by(ChatMessage.id.desc()).limit(200))).all()  # fmt: skip
    return {"messages": [_message(m) for m in reversed(rows)]}


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, ctx: CtxDep):
    await ctx.db.delete(await _own_conversation(ctx, conversation_id))
    await ctx.db.commit()


@router.post("/chat")
async def chat(body: ChatIn, ctx: CtxDep):
    """Server-sent events: start, step, delta, done or error."""
    await limit(f"chat:{ctx.user.id}", 30, 60)
    history: list[tuple[str, str]] = []
    if body.conversation_id:
        talk = await _own_conversation(ctx, body.conversation_id)
        rows = (await ctx.db.scalars(
            select(ChatMessage).where(ChatMessage.conversation_id == talk.id, ChatMessage.content != "")
            .order_by(ChatMessage.id.desc()).limit(HISTORY))).all()  # fmt: skip
        history = [(m.role, m.content[:8000]) for m in reversed(rows)]
        while history and history[0][0] != "user":
            history.pop(0)
    else:
        talk = Conversation(user_id=ctx.user.id, title=body.message[:80])
        ctx.db.add(talk)
        await ctx.db.flush()
    ctx.db.add(ChatMessage(conversation_id=talk.id, role="user", content=body.message))
    await ctx.db.commit()
    org, user, talk_id = ctx.org, ctx.user, talk.id
    ctx.db.expunge_all()
    await ctx.db.close()  # do not hold a database connection for the whole stream

    async def save(run_id, content, status, citations, steps) -> str:
        async with session_scope(org.id) as db:
            used = [c for c in citations if f"[{c['n']}]" in content]
            message = ChatMessage(conversation_id=talk_id, role="assistant", content=content, status=status,
                                  citations=used, steps=steps, run_id=run_id)  # fmt: skip
            db.add(message)
            await db.commit()
            return message.id

    async def produce(queue: asyncio.Queue):
        run, box, saved = None, None, False
        try:
            try:
                runtime.model_factory()  # fail before creating a run when there is no model
                run = await runtime.start_run(org.id, "assistant", "chat", f"conversation:{talk_id}")
            except AiUnavailable as exc:
                text, cites = await _documents_only(org.id, body.message, str(exc))
                await queue.put({"type": "delta", "text": text})
                mid = await save(None, text, "complete", cites, [])
                await queue.put({"type": "done", "message_id": mid, "citations": cites, "proposals": []})
                return
            box = Toolbox(org.id, user.id, run.id)
            async for event in runtime.stream(org.id, run, build_assistant(org, user, box), body.message, history):
                await queue.put(event)
            status = "complete" if run.status == "ok" and run.text else "failed"
            mid = await save(run.id, run.text, status, box.citations, run.steps)
            saved = True
            if status == "complete":
                used = [c for c in box.citations if f"[{c['n']}]" in run.text]
                await queue.put({"type": "done", "message_id": mid, "citations": used, "proposals": box.proposals})
            else:
                await queue.put({"type": "error", "message": run.error or "The assistant gave no answer. Please try again.",
                                 "proposals": box.proposals})  # fmt: skip
        except asyncio.CancelledError:
            if run and not saved:  # Stop was pressed, or the connection dropped: keep what was written
                await asyncio.shield(save(run.id, run.text, "stopped", box.citations if box else [], run.steps))
            raise
        except Exception:
            log.exception("chat failed")
            await queue.put({"type": "error", "message": "Something went wrong. Please try again."})
        finally:
            queue.put_nowait(None)

    async def events():
        queue: asyncio.Queue = asyncio.Queue()
        yield _sse({"type": "start", "conversation_id": talk_id})
        task = asyncio.create_task(produce(queue))
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), PING_SECONDS)
                except TimeoutError:
                    yield ": ping\n\n"  # keeps mobile networks and proxies from closing the stream
                    continue
                if event is None:
                    return
                yield _sse(event)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})  # fmt: skip


async def _documents_only(org_id: str, question: str, why: str) -> tuple[str, list[dict]]:
    """Still useful without a model: show the best matching passages, clearly labelled."""
    async with session_scope(org_id) as db:
        hits = (await search_documents(db, question))[:3]
        await note_gap(db, question, best_score(hits))
        await db.commit()
    if not hits:
        return f"{why}, and no matching document was found.", []
    cites = [h.citation(n) for n, h in enumerate(hits, 1)]
    body = "\n\n".join(f"**{h.title}** [{n}]\n\n{h.text[:700]}" for n, h in enumerate(hits, 1))
    return f"*{why}. These are the closest passages from your documents.*\n\n{body}", cites


@router.post("/messages/{message_id}/rate", status_code=204)
async def rate(message_id: str, body: RateIn, ctx: CtxDep):
    message = await fetch(ctx, ChatMessage, message_id, "Message")
    await _own_conversation(ctx, message.conversation_id)
    if message.role != "assistant":
        raise HTTPException(409, "Only answers can be rated")
    message.rating = body.rating
    if body.correction:
        if not ctx.can("manager"):
            raise HTTPException(403, "Only a manager can teach the assistant a corrected answer")
        question = await ctx.db.scalar(
            select(ChatMessage.content).where(ChatMessage.conversation_id == message.conversation_id,
                                              ChatMessage.role == "user", ChatMessage.id < message.id)
            .order_by(ChatMessage.id.desc()).limit(1))  # fmt: skip
        message.correction = body.correction
        await add_verified_answer(ctx.db, question or "Correction", body.correction, "internal")
    await ctx.db.commit()


# --- Approvals


@router.get("/approvals")
async def list_approvals(ctx: CtxDep, status: Literal["pending", "decided"] = "pending", limit: Limit = 50,
                         cursor: str | None = None):  # fmt: skip
    stmt = select(Approval).where(Approval.status == "pending" if status == "pending" else Approval.status != "pending")
    rows, following = await page(ctx, stmt, Approval, limit, cursor)
    count = await ctx.db.scalar(select(func.count(Approval.id)).where(Approval.status == "pending"))
    return {"items": [ApprovalOut.model_validate(r[0]) for r in rows], "next": following, "pending": count}


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
async def approve(approval_id: str, body: ApproveIn, ctx: CtxDep):
    approval = await approvals.approve(ctx.db, ctx.org, approval_id, ctx.user, body.payload_hash, body.payload)
    await ctx.db.commit()
    return approval


@router.post("/approvals/{approval_id}/reject", status_code=204)
async def reject(approval_id: str, ctx: CtxDep):
    await approvals.reject(ctx.db, approval_id, ctx.user)
    await ctx.db.commit()


# --- Metrics


@router.get("/metrics")
async def get_metrics(ctx: CtxDep, days: Annotated[int, Query(ge=1, le=365)] = 30):
    return {"business": await metrics.business_summary(ctx.db, ctx.org, days),
            "collections": await metrics.daily_collections(ctx.db, min(days, 90)),
            "ai": await metrics.ai_summary(ctx.db, ctx.org, days) if ctx.can("manager") else None}  # fmt: skip


@router.get("/agent-runs")
async def runs(ctx: ManagerCtx, limit: Limit = 50, cursor: str | None = None):
    rows, following = await page(ctx, select(AgentRun), AgentRun, limit, cursor)
    fields = ("id", "agent", "trigger", "status", "model", "input_tokens", "output_tokens", "latency_ms",
              "steps", "error", "created_at")  # fmt: skip
    return {"items": [{f: getattr(r, f) for f in fields} for (r,) in rows], "next": following}


@router.post("/agents/run-daily", status_code=202)
async def run_daily(ctx: ManagerCtx):
    await limit(f"daily-now:{ctx.org.id}", 6, 3600)
    await enqueue(ctx.db, "daily", ctx.org.id, dedupe=f"daily:{ctx.org.id}")
    await ctx.db.commit()
    return {"status": "queued", "model": get_settings().llm_model or None}
