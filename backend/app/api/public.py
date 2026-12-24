"""Pages a customer can open without an account: enquiry form, ticket tracking, invoice."""

import io
from urllib.parse import quote

import segno
from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy import select, update

from ..db import now, session_scope
from ..deps import client_ip, limit
from ..models import Contact, Invoice, Org, Ticket, TicketMessage
from ..security import digest
from ..services import records
from ..services.gst import STATES
from .schemas import PublicLead, PublicReply, PublicTicket

router = APIRouter(prefix="/public")


async def _org(db, slug: str) -> Org:
    org = await db.scalar(select(Org).where(Org.slug == slug))
    if org is None:
        raise HTTPException(404, "This page does not exist")
    return org


async def _contact(db, org: Org, body: PublicLead) -> Contact:
    phone = records.normalize_phone(body.phone, org.country)
    email = records.normalize_email(body.email)
    if not phone and not email:
        raise HTTPException(422, "Please enter a phone number or email")
    contact = await records.find_contact(db, phone, email)
    if contact is None:
        contact = Contact(name=body.name, phone=phone, email=email, source=body.source)
        db.add(contact)
    # An anonymous form may add consent but never change an existing customer's details.
    if body.consent and not contact.consent_at:
        contact.consent_at, contact.consent_source = now(), f"{body.source} form"
    await db.flush()
    return contact


async def _lead(org_id: str, body: PublicLead):
    async with session_scope(org_id) as db:
        org = await db.get(Org, org_id)
        contact = await _contact(db, org, body)
        title = (body.message or f"Enquiry from {body.name}").split("\n")[0][:200]
        deal = records.new_deal(org, title=title, contact_id=contact.id)
        db.add(deal)
        await db.flush()
        records.log_activity(db, "system", f"New enquiry from {body.source}", by="website", body=body.message,
                             contact_id=contact.id, deal_id=deal.id)  # fmt: skip
        await db.commit()


@router.post("/hooks/leads", status_code=201)
async def hook(body: PublicLead, x_api_key: str = Header(max_length=100)):
    """For websites, marketplaces and ad forms that push leads to us."""
    async with session_scope(system=True) as db:
        org_id = await db.scalar(select(Org.id).where(Org.hook_key_hash == digest(x_api_key)))
    if org_id is None:
        raise HTTPException(401, "Unknown API key")
    await limit(f"hook:{org_id}", 600, 60)
    await _lead(org_id, body)
    return {"ok": True}


@router.get("/{slug}")
async def business(slug: str):
    async with session_scope(system=True) as db:
        org = await _org(db, slug)
        return {"name": org.name, "phone": org.phone, "email": org.email}


@router.post("/{slug}/leads", status_code=201)
async def lead(slug: str, body: PublicLead, request: Request):
    await limit(f"public:{client_ip(request)}", 10, 3600)
    await limit(f"public-org:{slug}", 300, 3600)
    async with session_scope(system=True) as db:
        org = await _org(db, slug)
    if not body.website:  # a filled honeypot gets the same answer and is dropped
        await _lead(org.id, body)
    return {"ok": True}


@router.post("/{slug}/tickets", status_code=201)
async def ticket(slug: str, body: PublicTicket, request: Request):
    await limit(f"public:{client_ip(request)}", 10, 3600)
    await limit(f"public-org:{slug}", 300, 3600)
    async with session_scope(system=True) as db:
        org_id = (await _org(db, slug)).id
    if body.website:
        return {"ok": True}
    async with session_scope(org_id) as db:
        org = await db.get(Org, org_id)
        contact = await _contact(db, org, body)
        row = await records.create_ticket(db, org, subject=body.subject, body=body.message, contact=contact, channel="web")
        await db.commit()
        return {"ok": True, "number": row.number, "token": row.track_token}


async def _by_token(model, column, token: str):
    async with session_scope(system=True) as db:
        row = await db.scalar(select(model).where(column == token))
    if row is None:
        raise HTTPException(404, "This link is not valid")
    return row


@router.get("/tickets/{token}")
async def track(token: str):
    found = await _by_token(Ticket, Ticket.track_token, token)
    async with session_scope(found.org_id) as db:
        org = await db.get(Org, found.org_id)
        messages = (await db.scalars(
            select(TicketMessage).where(TicketMessage.ticket_id == found.id, TicketMessage.internal.is_(False))
            .order_by(TicketMessage.id))).all()  # fmt: skip
    return {"business": org.name, "number": found.number, "subject": found.subject, "status": found.status,
            "messages": [{"id": m.id, "author": m.author, "name": m.author_name, "body": m.body, "at": m.created_at}
                         for m in messages]}  # fmt: skip


@router.post("/tickets/{token}/messages", status_code=201)
async def customer_reply(token: str, body: PublicReply, request: Request):
    await limit(f"track:{client_ip(request)}", 30, 3600)
    found = await _by_token(Ticket, Ticket.track_token, token)
    async with session_scope(found.org_id) as db:
        row = await db.get(Ticket, found.id)
        contact = await db.get(Contact, row.contact_id) if row.contact_id else None
        db.add(TicketMessage(ticket_id=row.id, author="customer", body=body.body,
                             author_name=contact.name if contact else None))  # fmt: skip
        records.set_ticket_status(row, "open")
        await db.commit()
    return {"ok": True}


@router.get("/invoices/{token}")
async def invoice(token: str):
    i = await _by_token(Invoice, Invoice.share_token, token)
    if i.status == "draft":
        raise HTTPException(404, "This link is not valid")
    balance = i.total_minor - i.paid_minor
    upi = None
    if i.kind == "invoice" and i.status == "issued" and balance > 0 and i.currency == "INR" and i.seller.get("upi_id"):
        link = (f"upi://pay?pa={quote(i.seller['upi_id'])}&pn={quote(i.seller['name'])}"
                f"&am={balance / 100:.2f}&cu=INR&tn={quote(i.number)}")  # fmt: skip
        svg = io.BytesIO()
        segno.make(link, error="m").save(svg, kind="svg", scale=5, border=2, xmldecl=False)
        upi = {"link": link, "qr": svg.getvalue().decode()}
    return {
        "kind": i.kind, "number": i.number, "status": i.status, "issue_date": i.issue_date, "due_date": i.due_date,
        "place_of_supply": STATES.get(i.place_of_supply or ""), "currency": i.currency, "lines": i.lines,
        "seller": i.seller, "buyer": i.buyer, "subtotal_minor": i.subtotal_minor, "cgst_minor": i.cgst_minor,
        "sgst_minor": i.sgst_minor, "igst_minor": i.igst_minor, "total_minor": i.total_minor,
        "paid_minor": i.paid_minor, "notes": i.notes, "upi": upi,
    }  # fmt: skip


@router.post("/invoices/{token}/accept")
async def accept_quote(token: str, request: Request):
    await limit(f"track:{client_ip(request)}", 30, 3600)
    found = await _by_token(Invoice, Invoice.share_token, token)
    async with session_scope(found.org_id) as db:
        done = await db.execute(
            update(Invoice).where(Invoice.id == found.id, Invoice.kind == "quote", Invoice.status == "issued")
            .values(status="accepted"))  # fmt: skip
        if done.rowcount != 1:
            raise HTTPException(409, "This quotation is no longer open")
        records.log_activity(db, "system", f"Customer accepted quotation {found.number}", by="customer",
                             contact_id=found.contact_id, deal_id=found.deal_id)  # fmt: skip
        await records.touch(db, found.deal_id)
        await db.commit()
    return {"status": "accepted"}
