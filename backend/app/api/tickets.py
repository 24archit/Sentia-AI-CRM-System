from typing import Literal

from fastapi import APIRouter
from sqlalchemy import select

from ..deps import CtxDep
from ..models import Approval, Contact, Ticket, TicketMessage
from ..services import records
from ..services.jobs import enqueue
from .crm import Limit, check_links, fetch, page
from .schemas import ApprovalOut, MessageOut, ReplyIn, TicketIn, TicketOut, TicketPatch

router = APIRouter()


def _out(ticket: Ticket, name: str | None) -> TicketOut:
    out = TicketOut.model_validate(ticket)
    out.contact_name = name
    return out


@router.get("/tickets")
async def list_tickets(ctx: CtxDep, status: Literal["open", "pending", "resolved", "active"] = "active",
                       limit: Limit = 50, cursor: str | None = None):  # fmt: skip
    stmt = select(Ticket, Contact.name).outerjoin(Contact, Contact.id == Ticket.contact_id)
    stmt = stmt.where(Ticket.status != "resolved" if status == "active" else Ticket.status == status)
    rows, following = await page(ctx, stmt, Ticket, limit, cursor)
    return {"items": [_out(t, n) for t, n in rows], "next": following}


@router.post("/tickets", response_model=TicketOut, status_code=201)
async def create_ticket(body: TicketIn, ctx: CtxDep):
    contact = await fetch(ctx, Contact, body.contact_id, "Contact") if body.contact_id else None
    ticket = await records.create_ticket(ctx.db, ctx.org, subject=body.subject, body=body.body, contact=contact,
                                         channel=body.channel, priority=body.priority)  # fmt: skip
    await ctx.db.commit()
    return _out(ticket, contact.name if contact else None)


@router.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, ctx: CtxDep):
    ticket = await fetch(ctx, Ticket, ticket_id, "Ticket")
    contact = await ctx.db.get(Contact, ticket.contact_id) if ticket.contact_id else None
    messages = (await ctx.db.scalars(select(TicketMessage).where(TicketMessage.ticket_id == ticket_id)
                                     .order_by(TicketMessage.id))).all()  # fmt: skip
    twin = await ctx.db.get(Ticket, ticket.duplicate_of) if ticket.duplicate_of else None
    pending = (await ctx.db.scalars(select(Approval).where(
        Approval.action == "reply_ticket", Approval.status == "pending",
        Approval.payload["ticket_id"].as_string() == ticket_id).order_by(Approval.id.desc()).limit(3))).all()  # fmt: skip
    return {"ticket": _out(ticket, contact.name if contact else None),
            "messages": [MessageOut.model_validate(m) for m in messages],
            "contact_phone": contact.phone if contact else None,
            "duplicate": {"id": twin.id, "number": twin.number, "subject": twin.subject} if twin else None,
            "drafts": [ApprovalOut.model_validate(a) for a in pending]}  # fmt: skip


@router.patch("/tickets/{ticket_id}", response_model=TicketOut)
async def update_ticket(ticket_id: str, body: TicketPatch, ctx: CtxDep):
    ticket = await fetch(ctx, Ticket, ticket_id, "Ticket")
    data = body.model_dump(exclude_unset=True)
    await check_links(ctx, data)
    if status := data.pop("status", None):
        records.set_ticket_status(ticket, status)
    if data.get("priority"):
        ticket.due_at = records.sla_due(ctx.org, data["priority"], ticket.created_at)
    for key, value in data.items():
        if key != "priority" or value:
            setattr(ticket, key, value)
    ctx.audit("ticket.updated", "ticket", ticket.id, fields=list(body.model_fields_set))
    await ctx.db.commit()
    return _out(ticket, None)


@router.post("/tickets/{ticket_id}/messages", response_model=MessageOut, status_code=201)
async def reply(ticket_id: str, body: ReplyIn, ctx: CtxDep):
    ticket = await fetch(ctx, Ticket, ticket_id, "Ticket")
    message = records.add_reply(ctx.db, ticket, body.body, ctx.user.name, internal=body.internal)
    await ctx.db.commit()
    return message


@router.post("/tickets/{ticket_id}/draft", status_code=202)
async def draft(ticket_id: str, ctx: CtxDep):
    await fetch(ctx, Ticket, ticket_id, "Ticket")
    await enqueue(ctx.db, "draft_reply", ctx.org.id, {"ticket_id": ticket_id}, dedupe=f"draft:{ticket_id}")
    await ctx.db.commit()
    return {"status": "queued"}
