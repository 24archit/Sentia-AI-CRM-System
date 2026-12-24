import csv
import io
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ..agents.tools import like
from ..db import now
from ..deps import Ctx, CtxDep, ManagerCtx
from ..models import Activity, Contact, Deal, Invoice, Product, Ticket, User
from ..services import records
from ..services.ingest.parsers import decode
from ..services.ingest.pipeline import catalogue_changed
from .schemas import (
    ActivityIn,
    ActivityOut,
    ActivityPatch,
    ContactIn,
    ContactOut,
    DealIn,
    DealOut,
    DealPatch,
    ProductIn,
    ProductOut,
)  # fmt: skip

router = APIRouter()
Limit = Annotated[int, Query(ge=1, le=100)]


async def fetch(ctx: Ctx, model, id_: str | None, label: str):
    row = await ctx.db.get(model, id_) if id_ else None
    if row is None:
        raise HTTPException(404, f"{label} not found")
    return row


async def check_links(ctx: Ctx, data: dict):
    """Ids sent by the browser must belong to this organisation."""
    links = (("contact_id", Contact, "Contact"), ("deal_id", Deal, "Deal"), ("owner_id", User, "Team member"),
             ("assignee_id", User, "Team member"), ("product_id", Product, "Product"))  # fmt: skip
    for key, model, label in links:
        if data.get(key):
            await fetch(ctx, model, data[key], label)


async def page(ctx: Ctx, stmt, model, limit: int, cursor: str | None):
    """Newest first, by id. Stays fast at any depth, unlike OFFSET."""
    if cursor:
        stmt = stmt.where(model.id < cursor)
    rows = (await ctx.db.execute(stmt.order_by(model.id.desc()).limit(limit + 1))).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, rows[-1][0].id if more else None


# --- Contacts


def _contact_values(body: ContactIn, country: str) -> dict:
    data = body.model_dump(exclude={"consent"})
    data["phone"] = records.normalize_phone(body.phone, country)
    data["email"] = records.normalize_email(body.email)
    if data["gstin"]:
        data["state_code"] = data["gstin"][:2]
    return data


@router.get("/contacts")
async def list_contacts(ctx: CtxDep, q: str = "", limit: Limit = 50, cursor: str | None = None):
    stmt = select(Contact)
    if q.strip():
        p = like(q)
        stmt = stmt.where(or_(*(c.ilike(p, escape="\\") for c in
                                (Contact.name, Contact.company, Contact.phone, Contact.email))))  # fmt: skip
    rows, following = await page(ctx, stmt, Contact, limit, cursor)
    return {"items": [ContactOut.model_validate(r[0]) for r in rows], "next": following}


@router.post("/contacts", response_model=ContactOut, status_code=201)
async def create_contact(body: ContactIn, ctx: CtxDep):
    data = _contact_values(body, ctx.org.country)
    twin = await records.find_contact(ctx.db, data["phone"], data["email"])
    if twin:
        raise HTTPException(409, f"{twin.name} already has this phone or email")
    contact = Contact(**data, owner_id=ctx.user.id)
    if body.consent:
        contact.consent_at, contact.consent_source = now(), f"recorded by {ctx.user.name}"
    ctx.db.add(contact)
    await ctx.db.commit()
    return contact


@router.get("/contacts/export")
async def export_contacts(ctx: ManagerCtx):
    fields = ["name", "company", "phone", "email", "gstin", "state_code", "address", "source", "tags", "notes"]
    rows = (await ctx.db.scalars(select(Contact).order_by(Contact.id).limit(100_000))).all()
    ctx.audit("contacts.exported", "contact", None, rows=len(rows))
    await ctx.db.commit()

    def safe(v):
        v = ", ".join(v) if isinstance(v, list) else str(v or "")
        # Excel runs cells that start like a formula. Phone numbers keep their plus sign.
        return "'" + v if v[:1] in "=-@\t\r" or (v[:1] == "+" and not v[1:].isdigit()) else v

    out = io.StringIO()
    out.write("\ufeff")
    writer = csv.writer(out)
    writer.writerow(fields)
    writer.writerows([safe(getattr(r, f)) for f in fields] for r in rows)
    return StreamingResponse(iter([out.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="contacts.csv"'})  # fmt: skip


HEADERS = {
    "name": ("name", "full name", "customer", "customer name", "party name", "contact name"),
    "company": ("company", "business", "firm", "organisation", "organization"),
    "phone": ("phone", "mobile", "mobile no", "phone number", "contact no", "whatsapp", "contact number"),
    "email": ("email", "e-mail", "email address", "mail"),
    "gstin": ("gstin", "gst", "gst no", "gst number"),
    "address": ("address", "city", "location"),
    "notes": ("notes", "remarks", "comment", "comments", "requirement"),
}  # fmt: skip


@router.post("/contacts/import")
async def import_contacts(file: UploadFile, ctx: ManagerCtx):
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "CSV must be under 5 MB")
    rows = list(csv.DictReader(io.StringIO(decode(data))))
    if len(rows) > 10_000:
        raise HTTPException(413, "Import up to 10,000 contacts at a time")
    heads = {(h or "").strip().lower(): h for h in (rows[0] if rows else {})}
    columns = {k: next((heads[a] for a in names if a in heads), None) for k, names in HEADERS.items()}
    if not columns["name"]:
        raise HTTPException(422, "The file needs a 'Name' column")
    known = {v for row in (await ctx.db.execute(select(Contact.phone, Contact.email))).all() for v in row if v}
    added, skipped, errors = 0, 0, []
    for number, row in enumerate(rows, 2):
        values = {k: (row.get(c) or "").strip() for k, c in columns.items() if c}
        if not any(values.values()):
            continue
        try:
            data_ = _contact_values(ContactIn(**{**values, "source": "import"}), ctx.org.country)
        except ValueError as exc:
            detail = exc.errors()[0]["msg"] if hasattr(exc, "errors") else str(exc)
            errors.append({"row": number, "problem": detail.removeprefix("Value error, ")})
            continue
        keys = {data_["phone"], data_["email"]} - {None}
        if keys & known:
            skipped += 1
            continue
        known |= keys
        ctx.db.add(Contact(**data_, owner_id=ctx.user.id))
        added += 1
    ctx.audit("contacts.imported", "contact", None, added=added)
    await ctx.db.commit()
    return {"added": added, "skipped": skipped, "failed": len(errors), "errors": errors[:50]}


@router.get("/contacts/{contact_id}")
async def get_contact(contact_id: str, ctx: CtxDep):
    contact = await fetch(ctx, Contact, contact_id, "Contact")

    async def recent(model):
        return (await ctx.db.scalars(select(model).where(model.contact_id == contact_id)
                                     .order_by(model.id.desc()).limit(50))).all()  # fmt: skip

    deals, acts = await recent(Deal), await recent(Activity)
    tickets, bills = await recent(Ticket), await recent(Invoice)
    return {
        "contact": ContactOut.model_validate(contact),
        "deals": [_deal_out(ctx, d, contact, 0) for d in deals],
        "activities": [ActivityOut.model_validate(a) for a in acts],
        "tickets": [{"id": t.id, "number": t.number, "subject": t.subject, "status": t.status} for t in tickets],
        "invoices": [{"id": i.id, "kind": i.kind, "number": i.number, "status": i.status,
                      "total_minor": i.total_minor, "paid_minor": i.paid_minor} for i in bills],
    }  # fmt: skip


@router.put("/contacts/{contact_id}", response_model=ContactOut)
async def update_contact(contact_id: str, body: ContactIn, ctx: CtxDep):
    contact = await fetch(ctx, Contact, contact_id, "Contact")
    data = _contact_values(body, ctx.org.country)
    twin = await records.find_contact(ctx.db, data["phone"], data["email"])
    if twin and twin.id != contact.id:
        raise HTTPException(409, f"{twin.name} already has this phone or email")
    for key, value in data.items():
        setattr(contact, key, value)
    if body.consent is True and not contact.consent_at:
        contact.consent_at, contact.consent_source = now(), f"recorded by {ctx.user.name}"
    elif body.consent is False:
        contact.consent_at = contact.consent_source = None
    await ctx.db.commit()
    return contact


@router.delete("/contacts/{contact_id}", status_code=204)
async def delete_contact(contact_id: str, ctx: ManagerCtx):
    contact = await fetch(ctx, Contact, contact_id, "Contact")
    if await ctx.db.scalar(select(Invoice.id).where(Invoice.contact_id == contact_id).limit(1)):
        raise HTTPException(409, "This contact has quotes or invoices, which must be kept for your records")
    ctx.audit("contact.deleted", "contact", contact_id)
    await ctx.db.delete(contact)
    await ctx.db.commit()


# --- Deals


def _deal_out(ctx: Ctx, deal: Deal, contact: Contact | None, overdue: int) -> DealOut:
    out = DealOut.model_validate(deal)
    out.contact_name = contact.name if contact else None
    scored = records.score_deal(deal, contact, ctx.org.settings["stages"], overdue)
    out.score, out.reasons = scored["score"], scored["reasons"]
    return out


@router.get("/deals")
async def list_deals(ctx: CtxDep, status: Literal["open", "won", "lost"] = "open",
                     limit: Annotated[int, Query(ge=1, le=300)] = 200, cursor: str | None = None):  # fmt: skip
    stmt = select(Deal, Contact).join(Contact, Contact.id == Deal.contact_id).where(Deal.status == status)
    rows, following = await page(ctx, stmt, Deal, limit, cursor)
    late = dict((await ctx.db.execute(
        select(Activity.deal_id, func.count(Activity.id))
        .where(Activity.deal_id.in_([d.id for d, _ in rows]), Activity.kind == "task",
               Activity.done_at.is_(None), Activity.due_at < now()).group_by(Activity.deal_id))).all())  # fmt: skip
    return {"items": [_deal_out(ctx, d, c, late.get(d.id, 0)) for d, c in rows], "next": following}


@router.post("/deals", response_model=DealOut, status_code=201)
async def create_deal(body: DealIn, ctx: CtxDep):
    data = body.model_dump()
    await check_links(ctx, data)
    data["owner_id"] = data["owner_id"] or ctx.user.id
    deal = records.new_deal(ctx.org, **data)
    ctx.db.add(deal)
    await ctx.db.commit()
    return _deal_out(ctx, deal, await ctx.db.get(Contact, deal.contact_id), 0)


@router.get("/deals/{deal_id}")
async def get_deal(deal_id: str, ctx: CtxDep):
    deal = await fetch(ctx, Deal, deal_id, "Deal")
    acts = (await ctx.db.scalars(select(Activity).where(Activity.deal_id == deal_id)
                                 .order_by(Activity.id.desc()).limit(100))).all()  # fmt: skip
    late = sum(a.kind == "task" and not a.done_at and bool(a.due_at) and a.due_at < now() for a in acts)
    return {"deal": _deal_out(ctx, deal, await ctx.db.get(Contact, deal.contact_id), late),
            "activities": [ActivityOut.model_validate(a) for a in acts]}  # fmt: skip


@router.patch("/deals/{deal_id}", response_model=DealOut)
async def update_deal(deal_id: str, body: DealPatch, ctx: CtxDep):
    deal = await fetch(ctx, Deal, deal_id, "Deal")
    data = body.model_dump(exclude_unset=True)
    await check_links(ctx, data)
    change = records.move_deal(ctx.org, deal, stage=data.pop("stage", None), status=data.pop("status", None),
                               lost_reason=data.pop("lost_reason", None))  # fmt: skip
    if change:
        records.log_activity(ctx.db, "system", change, by=ctx.user.name, deal_id=deal.id, contact_id=deal.contact_id)
    for key, value in data.items():
        if value is not None or key in {"expected_close", "owner_id"}:
            setattr(deal, key, value)
    await ctx.db.commit()
    return _deal_out(ctx, deal, await ctx.db.get(Contact, deal.contact_id), 0)


@router.delete("/deals/{deal_id}", status_code=204)
async def delete_deal(deal_id: str, ctx: ManagerCtx):
    await ctx.db.delete(await fetch(ctx, Deal, deal_id, "Deal"))
    ctx.audit("deal.deleted", "deal", deal_id)
    await ctx.db.commit()


# --- Activities and tasks


@router.get("/tasks")
async def list_tasks(ctx: CtxDep, mine: bool = False, done: bool = False, limit: Limit = 100):
    stmt = select(Activity, Contact.name).outerjoin(Contact, Contact.id == Activity.contact_id)
    stmt = stmt.where(Activity.kind == "task", Activity.done_at.is_not(None) if done else Activity.done_at.is_(None))
    if mine:
        stmt = stmt.where(Activity.assignee_id == ctx.user.id)
    order = (Activity.done_at.desc(),) if done else (Activity.due_at.is_(None), Activity.due_at, Activity.id)
    rows = (await ctx.db.execute(stmt.order_by(*order).limit(limit))).all()
    return {"items": [{**ActivityOut.model_validate(a).model_dump(), "contact_name": n} for a, n in rows]}


@router.post("/activities", response_model=ActivityOut, status_code=201)
async def create_activity(body: ActivityIn, ctx: CtxDep):
    data = body.model_dump()
    await check_links(ctx, data)
    is_task = body.kind == "task"
    if is_task:
        data["assignee_id"] = data["assignee_id"] or ctx.user.id
    activity = Activity(**data, created_by=ctx.user.name, done_at=None if is_task else now())
    ctx.db.add(activity)
    if not is_task:
        await records.touch(ctx.db, body.deal_id)
    await ctx.db.commit()
    return activity


@router.patch("/activities/{activity_id}", response_model=ActivityOut)
async def update_activity(activity_id: str, body: ActivityPatch, ctx: CtxDep):
    activity = await fetch(ctx, Activity, activity_id, "Task")
    data = body.model_dump(exclude_unset=True)
    await check_links(ctx, data)
    done = data.pop("done", None)
    if done is not None:
        activity.done_at = now() if done else None
        if done:
            await records.touch(ctx.db, activity.deal_id)
    for key, value in data.items():
        if key != "title" or value:
            setattr(activity, key, value)
    await ctx.db.commit()
    return activity


# --- Products


@router.get("/products")
async def list_products(ctx: CtxDep, q: str = "", limit: Limit = 100, cursor: str | None = None):
    stmt = select(Product)
    if q.strip():
        p = like(q)
        stmt = stmt.where(or_(Product.name.ilike(p, escape="\\"), Product.sku.ilike(p, escape="\\")))
    rows, following = await page(ctx, stmt, Product, limit, cursor)
    return {"items": [ProductOut.model_validate(r[0]) for r in rows], "next": following}


async def _save_product(ctx: Ctx, product: Product):
    try:
        await ctx.db.flush()
    except IntegrityError:
        raise HTTPException(409, "Another product already uses this code") from None
    await catalogue_changed(ctx.db, ctx.org.id)
    await ctx.db.commit()
    return product


@router.post("/products", response_model=ProductOut, status_code=201)
async def create_product(body: ProductIn, ctx: CtxDep):
    product = Product(**body.model_dump())
    ctx.db.add(product)
    return await _save_product(ctx, product)


@router.put("/products/{product_id}", response_model=ProductOut)
async def update_product(product_id: str, body: ProductIn, ctx: CtxDep):
    product = await fetch(ctx, Product, product_id, "Product")
    for key, value in body.model_dump().items():
        setattr(product, key, value)
    return await _save_product(ctx, product)


@router.delete("/products/{product_id}", status_code=204)
async def delete_product(product_id: str, ctx: ManagerCtx):
    """Old quotes keep their own copy of the line, so deleting is safe."""
    await ctx.db.delete(await fetch(ctx, Product, product_id, "Product"))
    await catalogue_changed(ctx.db, ctx.org.id)
    await ctx.db.commit()
