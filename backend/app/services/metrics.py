"""Numbers people act on. All come from recorded rows; none are estimated."""

from datetime import date, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import now
from ..models import (
    AgentRun,
    Approval,
    ChatMessage,
    Contact,
    Deal,
    Document,
    EvalCase,
    EvalRun,
    Invoice,
    Org,
    Payment,
    Ticket,
)  # fmt: skip
from .records import open_invoice_total
from .search import search_documents


def _ratio(a, b) -> float | None:
    return round(a / b, 4) if b else None


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, round(p * (len(values) - 1)))]


async def business_summary(db: AsyncSession, org: Org, days: int, *, major_units=False) -> dict:
    since = now() - timedelta(days=days)
    first_day = date.today() - timedelta(days=days)
    money = (lambda v: (v or 0) / 100) if major_units else (lambda v: int(v or 0))

    async def one(stmt):
        return (await db.execute(stmt)).one()

    pipeline = (await db.execute(
        select(Deal.stage, func.count(), func.sum(Deal.value_minor))
        .where(Deal.status == "open").group_by(Deal.stage))).all()  # fmt: skip
    by_stage = {s: (n, v) for s, n, v in pipeline}
    won, lost, won_value = await one(
        select(func.count(case((Deal.status == "won", 1))), func.count(case((Deal.status == "lost", 1))),
               func.sum(case((Deal.status == "won", Deal.value_minor), else_=0)))
        .where(Deal.closed_at >= since))  # fmt: skip
    leads = await db.scalar(select(func.count(Contact.id)).where(Contact.created_at >= since))
    collected = await db.scalar(select(func.sum(Payment.amount_minor)).where(Payment.paid_on >= first_day))
    overdue_n, overdue_v = await one(
        select(func.count(Invoice.id), func.sum(Invoice.total_minor - Invoice.paid_minor))
        .where(Invoice.kind == "invoice", Invoice.status == "issued", Invoice.due_date < date.today()))  # fmt: skip
    tickets = (await db.execute(
        select(Ticket.created_at, Ticket.first_response_at, Ticket.due_at, Ticket.status)
        .where(Ticket.created_at >= since).limit(20_000))).all()  # fmt: skip
    waits = [(t.first_response_at - t.created_at).total_seconds() / 60 for t in tickets if t.first_response_at]
    judged = [t for t in tickets if t.first_response_at or (t.due_at and t.due_at < now())]
    met = sum(1 for t in judged if t.first_response_at and t.due_at and t.first_response_at <= t.due_at)
    stages = [*org.settings["stages"], *(s for s in by_stage if s not in org.settings["stages"])]
    return {
        "days": days, "currency": org.currency,
        "pipeline": [{"stage": s, "count": by_stage.get(s, (0, 0))[0], "value": money(by_stage.get(s, (0, 0))[1])}
                     for s in stages],
        "open_value": money(sum(v or 0 for _, v in by_stage.values())),
        "new_contacts": leads, "won": won, "lost": lost, "won_value": money(won_value),
        "win_rate": _ratio(won, won + lost),
        "collected": money(collected), "outstanding": money(await open_invoice_total(db)),
        "overdue_count": overdue_n, "overdue_value": money(overdue_v),
        "tickets": len(tickets),
        "open_tickets": await db.scalar(select(func.count(Ticket.id)).where(Ticket.status != "resolved")),
        "first_reply_minutes": round(_percentile(waits, 0.5), 1) if waits else None,
        "sla_met": _ratio(met, len(judged)),
    }  # fmt: skip


async def daily_collections(db: AsyncSession, days: int) -> list[dict]:
    first = date.today() - timedelta(days=days - 1)
    rows = dict((await db.execute(
        select(Payment.paid_on, func.sum(Payment.amount_minor)).where(Payment.paid_on >= first)
        .group_by(Payment.paid_on))).all())  # fmt: skip
    return [{"day": (d := first + timedelta(days=i)).isoformat(), "value": int(rows.get(d) or 0)}
            for i in range(days)]  # fmt: skip


async def ai_summary(db: AsyncSession, org: Org, days: int) -> dict:
    since = now() - timedelta(days=days)
    runs = (await db.execute(
        select(AgentRun.agent, AgentRun.status, AgentRun.latency_ms, AgentRun.first_token_ms,
               AgentRun.input_tokens, AgentRun.output_tokens, AgentRun.cost_usd, AgentRun.top_score)
        .where(AgentRun.created_at >= since).order_by(AgentRun.id.desc()).limit(20_000))).all()  # fmt: skip
    agents: dict[str, list] = {}
    for r in runs:
        agents.setdefault(r.agent, []).append(r)
    decided = dict((await db.execute(
        select(Approval.agent, func.count()).where(Approval.decided_at >= since).group_by(Approval.agent))).all())  # fmt: skip
    outcome = (await db.execute(
        select(func.count(case((Approval.status == "done", 1))), func.count(case((Approval.status == "rejected", 1))),
               func.count(case((Approval.edited & (Approval.status == "done"), 1))))
        .where(Approval.decided_at >= since))).one()  # fmt: skip
    up, down = (await db.execute(
        select(func.count(case((ChatMessage.rating == 1, 1))), func.count(case((ChatMessage.rating == -1, 1))))
        .where(ChatMessage.created_at >= since))).one()  # fmt: skip
    grounded = [r for r in runs if r.top_score is not None]
    last_eval = await db.scalar(select(EvalRun).order_by(EvalRun.id.desc()).limit(1))
    from ..agents.runtime import tokens_this_month

    return {
        "days": days, "runs": len(runs),
        "agents": [{
            "agent": name, "runs": len(rs), "decided": decided.get(name, 0),
            "success_rate": _ratio(sum(r.status == "ok" for r in rs), sum(r.status != "running" for r in rs)),
            "p50_ms": _percentile([r.latency_ms for r in rs if r.latency_ms], 0.5),
            "p95_ms": _percentile([r.latency_ms for r in rs if r.latency_ms], 0.95),
            "first_token_ms": _percentile([r.first_token_ms for r in rs if r.first_token_ms], 0.5),
            "tokens": sum(r.input_tokens + r.output_tokens for r in rs),
            "cost_usd": round(sum(r.cost_usd for r in rs), 4),
        } for name, rs in sorted(agents.items())],
        "approved": outcome[0], "rejected": outcome[1], "approved_after_edit": outcome[2],
        "acceptance_rate": _ratio(outcome[0], outcome[0] + outcome[1]),
        "helpful": up, "not_helpful": down, "helpful_rate": _ratio(up, up + down),
        "document_coverage": _ratio(sum(r.top_score >= 0 for r in grounded), len(grounded)),
        "tokens_this_month": await tokens_this_month(db), "token_limit": org.monthly_token_limit,
        "last_eval": {"hit_at_1": last_eval.hit_at_1, "hit_at_5": last_eval.hit_at_5, "mrr": last_eval.mrr,
                      "cases": last_eval.cases, "at": last_eval.created_at} if last_eval else None,
    }  # fmt: skip


async def run_eval(db: AsyncSession) -> EvalRun | None:
    """Ask every test question and check where the expected source ranks. No LLM cost."""
    cases = (await db.scalars(select(EvalCase).order_by(EvalCase.id).limit(200))).all()
    if not cases:
        return None
    titles = dict((await db.execute(select(Document.id, Document.title))).all())
    results, ranks = [], []
    for case_ in cases:
        hits = await search_documents(db, case_.question, limit=5)
        rank = next((n for n, h in enumerate(hits, 1)
                     if (not case_.document_id or h.document_id == case_.document_id)
                     and (not case_.must_contain or case_.must_contain.lower() in h.text.lower())), None)  # fmt: skip
        ranks.append(rank)
        results.append({"question": case_.question, "rank": rank, "found": hits[0].title if hits else None,
                        "expected": titles.get(case_.document_id) or case_.must_contain})  # fmt: skip
    n = len(cases)
    run = EvalRun(cases=n, hit_at_1=sum(r == 1 for r in ranks) / n, hit_at_5=sum(r is not None for r in ranks) / n,
                  mrr=sum(1 / r for r in ranks if r) / n, results=results)  # fmt: skip
    db.add(run)
    await db.flush()
    return run
