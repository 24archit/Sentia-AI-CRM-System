"""Business rules shared by the API, the public forms and the agents."""

import re
import secrets
from datetime import date, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import now
from ..models import Activity, Contact, Counter, Deal, Invoice, Org, Payment, Ticket, TicketMessage
from . import gst
from .industries import DEFAULT_SLA_HOURS
from .jobs import enqueue


class RuleError(ValueError):
    """Shown to the person as is."""


DIAL = {"IN": "91", "US": "1", "CA": "1", "GB": "44", "AE": "971", "SG": "65", "AU": "61"}


def normalize_phone(value: str | None, country: str = "IN") -> str | None:
    if not value or not value.strip():
        return None
    digits = re.sub(r"\D", "", value)
    if value.strip().startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif country == "IN":
        digits = digits.lstrip("0")
        if len(digits) == 10:
            digits = "91" + digits
    else:
        code = DIAL.get(country, "")
        if not (digits.startswith(code) and len(digits) > 10):
            digits = code + digits.lstrip("0")
    if not 8 <= len(digits) <= 15:
        raise RuleError("Phone number does not look right")
    return "+" + digits


def normalize_email(value: str | None) -> str | None:
    value = (value or "").strip().lower()
    if not value:
        return None
    if len(value) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise RuleError("Email address does not look right")
    return value


async def next_number(db: AsyncSession, org_id: str, key: str) -> int:
    """Gap-free sequence: it rolls back together with the caller's transaction."""
    bump = (
        update(Counter).where(Counter.key == key).values(value=Counter.value + 1)
        .returning(Counter.value).execution_options(synchronize_session=False)
    )  # fmt: skip
    value = await db.scalar(bump)
    if value is None:
        try:
            async with db.begin_nested():
                db.add(Counter(org_id=org_id, key=key, value=0))
        except IntegrityError:
            pass
        value = await db.scalar(bump)
    return value


async def find_contact(db: AsyncSession, phone: str | None, email: str | None) -> Contact | None:
    for column, value in ((Contact.phone, phone), (Contact.email, email)):
        if value:
            found = await db.scalar(select(Contact).where(column == value).order_by(Contact.id).limit(1))
            if found:
                return found
    return None


async def touch(db: AsyncSession, deal_id: str | None):
    if deal_id:
        await db.execute(update(Deal).where(Deal.id == deal_id).values(last_activity_at=now()))


def new_deal(org: Org, **values) -> Deal:
    t = now()
    stage = values.pop("stage", None) or org.settings["stages"][0]
    if stage not in org.settings["stages"]:
        raise RuleError(f"'{stage}' is not one of your pipeline stages")
    return Deal(stage=stage, stage_changed_at=t, last_activity_at=t, **values)


def move_deal(org: Org, deal: Deal, *, stage: str | None = None, status: str | None = None,
              lost_reason: str | None = None) -> str | None:  # fmt: skip
    """Apply a pipeline change and describe it, or return None if nothing changed."""
    before = (deal.stage, deal.status)
    if stage and stage != deal.stage:
        if stage not in org.settings["stages"]:
            raise RuleError(f"'{stage}' is not one of your pipeline stages")
        deal.stage, deal.stage_changed_at = stage, now()
    if status and status != deal.status:
        if status not in {"open", "won", "lost"}:
            raise RuleError("Status must be open, won or lost")
        deal.status = status
        deal.closed_at = None if status == "open" else now()
    if status == "lost" and lost_reason:
        deal.lost_reason = lost_reason[:200]
    if (deal.stage, deal.status) == before:
        return None
    deal.last_activity_at = now()
    return f"Marked {deal.status}" if deal.status != before[1] else f"Moved from {before[0]} to {deal.stage}"


def score_deal(deal: Deal, contact: Contact | None, stages: list[str], overdue: int = 0) -> dict:
    """An explainable 0-100 score. Rules, not a model: every point has a reason."""
    if deal.status != "open":
        return {"score": 100 if deal.status == "won" else 0, "reasons": []}
    quiet = (now() - deal.last_activity_at).days
    position = stages.index(deal.stage) if deal.stage in stages else 0
    points = [(20, "Every open deal")]
    points.append((round(40 * (position + 1) / max(len(stages), 1)), f"Stage: {deal.stage}"))
    if quiet <= 2:
        points.append((25, "Active in the last 2 days"))
    elif quiet <= 7:
        points.append((12, "Active this week"))
    elif quiet > 14:
        points.append((-20, f"No activity for {quiet} days"))
    if contact and (contact.phone or contact.email):
        points.append((8, "Contact details available"))
    else:
        points.append((-10, "No phone or email"))
    if deal.expected_close and deal.expected_close < date.today():
        points.append((-10, "Expected close date has passed"))
    if deal.value_minor:
        points.append((7, "Value is known"))
    if overdue:
        points.append((-5 * min(overdue, 3), f"{overdue} overdue task(s)"))
    score = max(0, min(100, sum(p for p, _ in points)))
    return {"score": score, "reasons": [{"points": p, "text": t} for p, t in points]}


# --- Tickets ---------------------------------------------------------------


def sla_due(org: Org, priority: str, start=None):
    hours = {**DEFAULT_SLA_HOURS, **org.settings.get("sla_hours", {})}[priority]
    return (start or now()) + timedelta(hours=hours)


async def create_ticket(db: AsyncSession, org: Org, *, subject: str, body: str,
                        contact: Contact | None, channel: str, priority: str = "normal") -> Ticket:  # fmt: skip
    ticket = Ticket(
        number=await next_number(db, org.id, "ticket"), subject=subject[:240], channel=channel,
        contact_id=contact.id if contact else None, priority=priority,
        due_at=sla_due(org, priority), track_token=secrets.token_urlsafe(24),
    )  # fmt: skip
    db.add(ticket)
    await db.flush()
    db.add(TicketMessage(ticket_id=ticket.id, author="customer", body=body,
                         author_name=contact.name if contact else None))  # fmt: skip
    await enqueue(db, "triage", org.id, {"ticket_id": ticket.id})
    return ticket


def add_reply(db: AsyncSession, ticket: Ticket, body: str, author_name: str,
              *, internal: bool = False, ai_drafted: bool = False) -> TicketMessage:  # fmt: skip
    message = TicketMessage(ticket_id=ticket.id, author="team", author_name=author_name, body=body,
                            internal=internal, ai_drafted=ai_drafted)  # fmt: skip
    db.add(message)
    if not internal:
        ticket.first_response_at = ticket.first_response_at or now()
        if ticket.status == "open":
            ticket.status = "pending"
    return message


def set_ticket_status(ticket: Ticket, status: str):
    ticket.status = status
    ticket.resolved_at = (ticket.resolved_at or now()) if status == "resolved" else None


# --- Quotes and invoices -----------------------------------------------------


def price_invoice(org: Org, contact: Contact, invoice: Invoice):
    """Recalculate a draft. Tax type follows place of supply against the seller's state."""
    supply = invoice.place_of_supply or contact.state_code or org.state_code
    invoice.place_of_supply = supply
    totals = gst.compute(
        invoice.lines,
        taxed=bool(org.gstin) if org.country == "IN" else True,
        interstate=org.country != "IN" or bool(supply and org.state_code and supply != org.state_code),
    )
    for key, value in totals.items():
        setattr(invoice, key, value)


async def issue_invoice(db: AsyncSession, org: Org, invoice: Invoice, day: date | None = None):
    # Lock first: two people pressing Issue must not consume two numbers.
    claimed = await db.execute(
        update(Invoice).where(Invoice.id == invoice.id, Invoice.status == "draft")
        .values(status="issued").execution_options(synchronize_session=False)
    )  # fmt: skip
    if claimed.rowcount != 1:
        raise RuleError("Only a draft can be issued")
    await db.refresh(invoice)
    contact = await db.get(Contact, invoice.contact_id)
    if org.country == "IN" and org.gstin and not org.state_code:
        raise RuleError("Set your business state in Settings before issuing")
    day = day or date.today()
    price_invoice(org, contact, invoice)
    if invoice.total_minor <= 0:
        raise RuleError("Total must be more than zero")
    sequence = await next_number(db, org.id, f"{invoice.kind}:{gst.financial_year(day)}")
    invoice.number = gst.document_number(invoice.kind, day, sequence)
    invoice.issue_date = day
    invoice.due_date = invoice.due_date or day + timedelta(days=15)
    fields = ("name", "gstin", "state_code", "address", "phone", "email")
    invoice.seller = {f: getattr(org, f) for f in fields} | {"upi_id": org.upi_id}
    invoice.buyer = {f: getattr(contact, f) for f in fields} | {"company": contact.company}
    await touch(db, invoice.deal_id)


async def record_payment(db: AsyncSession, invoice: Invoice, *, amount_minor: int, method: str,
                         reference: str | None, paid_on: date, user_id: str) -> Payment:  # fmt: skip
    if invoice.kind != "invoice":
        raise RuleError("Payments are recorded against invoices")
    if amount_minor <= 0:
        raise RuleError("Amount must be more than zero")
    # One conditional update keeps two simultaneous payments from overpaying.
    done = await db.execute(
        update(Invoice)
        .where(Invoice.id == invoice.id, Invoice.status == "issued",
               Invoice.paid_minor + amount_minor <= Invoice.total_minor)
        .values(paid_minor=Invoice.paid_minor + amount_minor)
        .execution_options(synchronize_session=False)
    )  # fmt: skip
    if done.rowcount != 1:
        raise RuleError("Amount is more than the balance, or the invoice is not open for payment")
    payment = Payment(invoice_id=invoice.id, amount_minor=amount_minor, method=method,
                      reference=reference, paid_on=paid_on, recorded_by=user_id)  # fmt: skip
    db.add(payment)
    await db.refresh(invoice)
    if invoice.paid_minor == invoice.total_minor:
        invoice.status = "paid"
    return payment


async def open_invoice_total(db: AsyncSession) -> int:
    return await db.scalar(
        select(func.coalesce(func.sum(Invoice.total_minor - Invoice.paid_minor), 0))
        .where(Invoice.kind == "invoice", Invoice.status == "issued")
    )  # fmt: skip


def log_activity(db: AsyncSession, kind: str, title: str, *, by: str, **links) -> Activity:
    activity = Activity(kind=kind, title=title[:240], created_by=by, done_at=now(), **links)
    db.add(activity)
    return activity
