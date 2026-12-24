"""The only door between an agent and a change.

Agents never write to the CRM directly. They file a proposal here; code in this
file validates it, a person decides (unless the business allowed that action to
run by itself), and the exact payload that was approved is what runs, once.
"""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import now
from ..models import Activity, Approval, AuditLog, Contact, Deal, Document, Invoice, Org, Product, Ticket, User
from ..security import ROLES, new_token
from . import records
from .ingest.pipeline import queue_document
from .records import RuleError


class _Action(BaseModel):
    model_config = {"extra": "forbid"}


class CreateTask(_Action):
    title: str = Field(min_length=2, max_length=240)
    due_on: date | None = None
    contact_id: str | None = None
    deal_id: str | None = None


class AddNote(_Action):
    text: str = Field(min_length=2, max_length=4000)
    contact_id: str | None = None
    deal_id: str | None = None


class MoveDeal(_Action):
    deal_id: str
    stage: str | None = None
    status: Literal["open", "won", "lost"] | None = None
    lost_reason: str | None = Field(default=None, max_length=200)


class ReplyTicket(_Action):
    ticket_id: str
    body: str = Field(min_length=2, max_length=6000)
    resolve: bool = False


class SendMessage(_Action):
    contact_id: str
    body: str = Field(min_length=2, max_length=3000)
    deal_id: str | None = None
    invoice_id: str | None = None


class QuoteLine(_Action):
    product_id: str
    qty: float = Field(gt=0, le=1_000_000)
    discount_pct: float = Field(default=0, ge=0, le=100)


class CreateQuote(_Action):
    contact_id: str
    deal_id: str | None = None
    lines: list[QuoteLine] = Field(min_length=1, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class PublishDocument(_Action):
    title: str = Field(min_length=2, max_length=240)
    markdown: str = Field(min_length=20, max_length=60_000)


SCHEMAS: dict[str, type[_Action]] = {
    "create_task": CreateTask, "add_note": AddNote, "move_deal": MoveDeal,
    "reply_ticket": ReplyTicket, "send_message": SendMessage, "create_quote": CreateQuote,
    "publish_document": PublishDocument,
}  # fmt: skip
# Anything a customer sees, or that carries a price, always waits for a person.
CAN_AUTOMATE = {"create_task", "add_note", "move_deal"}
NEEDS_ROLE = {"publish_document": "manager"}
REFERENCES = {"contact_id": Contact, "deal_id": Deal, "ticket_id": Ticket, "invoice_id": Invoice}


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def validate(db: AsyncSession, org: Org, action: str, payload: dict) -> dict:
    if action not in SCHEMAS:
        raise RuleError(f"Unknown action '{action}'")
    try:
        data = SCHEMAS[action].model_validate(payload)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:4])
        raise RuleError(problems) from exc
    clean = data.model_dump(mode="json", exclude_none=True)
    for field, model in REFERENCES.items():
        if clean.get(field) and await db.get(model, clean[field]) is None:
            raise RuleError(f"{field} does not match any record")
    for line in clean.get("lines", []):
        if await db.get(Product, line["product_id"]) is None:
            raise RuleError("product_id does not match any product")
    if action == "move_deal" and clean.get("stage") and clean["stage"] not in org.settings["stages"]:
        raise RuleError(f"stage must be one of {org.settings['stages']}")
    return clean


async def propose(db: AsyncSession, org: Org, action: str, payload: dict, *, title: str, agent: str,
                  reason: str | None = None, user: User | None = None, run_id: str | None = None,
                  dedupe_key: str | None = None) -> Approval | None:  # fmt: skip
    clean = await validate(db, org, action, payload)
    if dedupe_key:
        recent = now() - timedelta(days=7)
        if await db.scalar(select(Approval.id).where(
                Approval.dedupe_key == dedupe_key, Approval.created_at > recent).limit(1)):  # fmt: skip
            return None
    approval = Approval(
        action=action, title=title[:240], reason=(reason or "")[:1000] or None, payload=clean,
        payload_hash=payload_hash(clean), agent=agent, run_id=run_id, dedupe_key=dedupe_key,
        requested_by=user.id if user else None, expires_at=now() + timedelta(days=7),
    )  # fmt: skip
    db.add(approval)
    await db.flush()
    if action in CAN_AUTOMATE and org.settings.get("autonomy", {}).get(action) == "auto":
        approval.automatic = True
        await _execute(db, org, approval, user)
    return approval


async def approve(db: AsyncSession, org: Org, approval_id: str, user: User, seen_hash: str,
                  edited: dict | None = None) -> Approval:  # fmt: skip
    approval = await db.get(Approval, approval_id)
    if approval is None:
        raise RuleError("This proposal no longer exists")
    if ROLES[user.role] < ROLES[NEEDS_ROLE.get(approval.action, "staff")]:
        raise RuleError("You do not have permission to approve this")
    values = {"status": "executing", "decided_by": user.id, "decided_at": now()}
    if edited is not None:
        clean = await validate(db, org, approval.action, edited)
        values |= {"payload": clean, "payload_hash": payload_hash(clean),
                   "edited": payload_hash(clean) != approval.payload_hash}  # fmt: skip
    # Only one click can move it out of pending, and only for the text that was on screen.
    won = await db.execute(
        update(Approval)
        .where(Approval.id == approval_id, Approval.status == "pending",
               Approval.payload_hash == seen_hash, Approval.expires_at > now())
        .values(**values).execution_options(synchronize_session=False)
    )  # fmt: skip
    if won.rowcount != 1:
        raise RuleError("This was already decided, has expired, or changed. Refresh and look again.")
    await db.refresh(approval)
    await _execute(db, org, approval, user)
    return approval


async def reject(db: AsyncSession, approval_id: str, user: User) -> None:
    done = await db.execute(
        update(Approval).where(Approval.id == approval_id, Approval.status == "pending")
        .values(status="rejected", decided_by=user.id, decided_at=now())
    )  # fmt: skip
    if done.rowcount != 1:
        raise RuleError("This was already decided")


async def _execute(db: AsyncSession, org: Org, approval: Approval, user: User | None) -> None:
    try:
        async with db.begin_nested():
            await validate(db, org, approval.action, approval.payload)  # records may have gone since
            approval.result = await _RUN[approval.action](db, org, approval, user)
            approval.status = "done"
    except RuleError as exc:
        approval.status, approval.result = "failed", {"error": str(exc)}
    db.add(AuditLog(
        actor=user.id if user else approval.agent, action=f"agent.{approval.action}",
        entity="approval", entity_id=approval.id,
        data={"status": approval.status, "automatic": approval.automatic, "edited": approval.edited},
    ))  # fmt: skip


async def _create_task(db, org, a, user):
    p = a.payload
    due = datetime.fromisoformat(p["due_on"]).replace(hour=4, minute=30, tzinfo=UTC) if p.get("due_on") else None
    task = Activity(kind="task", title=p["title"], due_at=due, contact_id=p.get("contact_id"),
                    deal_id=p.get("deal_id"), created_by=a.agent,
                    assignee_id=user.id if user else None)  # fmt: skip
    db.add(task)
    await db.flush()
    return {"activity_id": task.id}


async def _add_note(db, org, a, user):
    p = a.payload
    note = records.log_activity(db, "note", p["text"][:120], by=a.agent, body=p["text"],
                                contact_id=p.get("contact_id"), deal_id=p.get("deal_id"))  # fmt: skip
    await db.flush()
    return {"activity_id": note.id}


async def _move_deal(db, org, a, user):
    p = a.payload
    deal = await db.get(Deal, p["deal_id"])
    change = records.move_deal(org, deal, stage=p.get("stage"), status=p.get("status"),
                               lost_reason=p.get("lost_reason"))  # fmt: skip
    if change:
        records.log_activity(db, "system", change, by=a.agent, deal_id=deal.id, contact_id=deal.contact_id)
    return {"deal_id": deal.id, "change": change}


async def _reply_ticket(db, org, a, user):
    p = a.payload
    ticket = await db.get(Ticket, p["ticket_id"])
    records.add_reply(db, ticket, p["body"], user.name if user else org.name, ai_drafted=True)
    if p.get("resolve"):
        records.set_ticket_status(ticket, "resolved")
    return {"ticket_id": ticket.id}


async def _send_message(db, org, a, user):
    """Hands back a WhatsApp link: the person presses send in their own WhatsApp."""
    from urllib.parse import quote

    p = a.payload
    contact = await db.get(Contact, p["contact_id"])
    if not contact.phone:
        raise RuleError("This contact has no phone number")
    records.log_activity(db, "whatsapp", "WhatsApp message prepared", by=a.agent, body=p["body"],
                         contact_id=contact.id, deal_id=p.get("deal_id"))  # fmt: skip
    await records.touch(db, p.get("deal_id"))
    return {"open_url": f"https://wa.me/{contact.phone.lstrip('+')}?text={quote(p['body'])}"}


async def _create_quote(db, org, a, user):
    p = a.payload
    contact = await db.get(Contact, p["contact_id"])
    lines = []
    for line in p["lines"]:
        product = await db.get(Product, line["product_id"])  # price comes from the catalogue, never the model
        lines.append(line_from_product(product, line["qty"], line.get("discount_pct", 0)))
    quote = Invoice(kind="quote", contact_id=contact.id, deal_id=p.get("deal_id"), lines=lines,
                    currency=org.currency, notes=p.get("notes"), share_token=new_token())  # fmt: skip
    records.price_invoice(org, contact, quote)
    db.add(quote)
    await db.flush()
    return {"invoice_id": quote.id}


def line_from_product(product: Product, qty: float, discount_pct: float = 0) -> dict:
    return {"product_id": product.id, "name": product.name, "hsn": product.hsn, "unit": product.unit,
            "qty": qty, "rate_minor": product.price_minor, "discount_pct": discount_pct,
            "gst_rate": product.gst_rate}  # fmt: skip


async def _publish_document(db, org, a, user):
    doc = Document(title=a.payload["title"], source="generated", content=a.payload["markdown"])
    db.add(doc)
    await db.flush()
    await queue_document(db, doc)
    return {"document_id": doc.id}


_RUN = {
    "create_task": _create_task, "add_note": _add_note, "move_deal": _move_deal,
    "reply_ticket": _reply_ticket, "send_message": _send_message, "create_quote": _create_quote,
    "publish_document": _publish_document,
}  # fmt: skip
