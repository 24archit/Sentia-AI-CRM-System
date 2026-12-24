from typing import Literal

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..deps import Ctx, CtxDep, ManagerCtx
from ..models import Contact, Invoice, Payment
from ..security import new_token
from ..services import records
from .crm import Limit, check_links, fetch, page
from .schemas import InvoiceIn, InvoiceOut, PaymentIn

router = APIRouter()


def _out(invoice: Invoice, contact_name: str | None) -> InvoiceOut:
    out = InvoiceOut.model_validate(invoice)
    out.contact_name = contact_name
    return out


async def _apply(ctx: Ctx, invoice: Invoice, body: InvoiceIn):
    data = body.model_dump()
    await check_links(ctx, data)
    for line in data["lines"]:
        await check_links(ctx, {"product_id": line["product_id"]})
    for key, value in data.items():
        setattr(invoice, key, value)
    contact = await ctx.db.get(Contact, body.contact_id)
    records.price_invoice(ctx.org, contact, invoice)
    return contact


@router.get("/invoices")
async def list_invoices(ctx: CtxDep, kind: Literal["quote", "invoice"] = "invoice", status: str | None = None,
                        limit: Limit = 50, cursor: str | None = None):  # fmt: skip
    stmt = select(Invoice, Contact.name).join(Contact, Contact.id == Invoice.contact_id).where(Invoice.kind == kind)
    if status:
        stmt = stmt.where(Invoice.status == status)
    rows, following = await page(ctx, stmt, Invoice, limit, cursor)
    return {"items": [_out(i, n) for i, n in rows], "next": following}


@router.post("/invoices", response_model=InvoiceOut, status_code=201)
async def create_invoice(body: InvoiceIn, ctx: CtxDep):
    invoice = Invoice(status="draft", currency=ctx.org.currency, share_token=new_token(), paid_minor=0)
    contact = await _apply(ctx, invoice, body)
    ctx.db.add(invoice)
    await ctx.db.commit()
    return _out(invoice, contact.name)


@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: str, ctx: CtxDep):
    invoice = await fetch(ctx, Invoice, invoice_id, "Invoice")
    contact = await ctx.db.get(Contact, invoice.contact_id)
    paid = (await ctx.db.scalars(select(Payment).where(Payment.invoice_id == invoice_id).order_by(Payment.id))).all()
    return {"invoice": _out(invoice, contact.name), "contact_phone": contact.phone,
            "payments": [{"id": p.id, "amount_minor": p.amount_minor, "method": p.method,
                          "reference": p.reference, "paid_on": p.paid_on} for p in paid]}  # fmt: skip


@router.put("/invoices/{invoice_id}", response_model=InvoiceOut)
async def update_invoice(invoice_id: str, body: InvoiceIn, ctx: CtxDep):
    invoice = await fetch(ctx, Invoice, invoice_id, "Invoice")
    if invoice.status != "draft" or body.kind != invoice.kind:
        raise HTTPException(409, "Only a draft can be edited. Cancel this one and create a new one instead.")
    contact = await _apply(ctx, invoice, body)
    await ctx.db.commit()
    return _out(invoice, contact.name)


@router.delete("/invoices/{invoice_id}", status_code=204)
async def delete_draft(invoice_id: str, ctx: CtxDep):
    invoice = await fetch(ctx, Invoice, invoice_id, "Invoice")
    if invoice.status != "draft":
        raise HTTPException(409, "Only a draft can be deleted")
    await ctx.db.delete(invoice)
    await ctx.db.commit()


@router.post("/invoices/{invoice_id}/issue", response_model=InvoiceOut)
async def issue(invoice_id: str, ctx: CtxDep):
    invoice = await fetch(ctx, Invoice, invoice_id, "Invoice")
    await records.issue_invoice(ctx.db, ctx.org, invoice)
    ctx.audit("invoice.issued", invoice.kind, invoice.id, number=invoice.number, total=invoice.total_minor)
    await ctx.db.commit()
    return _out(invoice, invoice.buyer["name"])


@router.post("/invoices/{invoice_id}/payments", response_model=InvoiceOut)
async def pay(invoice_id: str, body: PaymentIn, ctx: CtxDep):
    invoice = await fetch(ctx, Invoice, invoice_id, "Invoice")
    await records.record_payment(ctx.db, invoice, **body.model_dump(), user_id=ctx.user.id)
    ctx.audit("invoice.payment", "invoice", invoice.id, amount=body.amount_minor, method=body.method)
    await ctx.db.commit()
    return _out(invoice, invoice.buyer["name"])


@router.post("/invoices/{invoice_id}/cancel", response_model=InvoiceOut)
async def cancel(invoice_id: str, ctx: ManagerCtx):
    invoice = await fetch(ctx, Invoice, invoice_id, "Invoice")
    if invoice.status not in {"issued", "accepted"} or invoice.paid_minor:
        raise HTTPException(409, "Only an unpaid, issued document can be cancelled")
    invoice.status = "cancelled"  # the number stays used, as GST rules expect
    ctx.audit("invoice.cancelled", invoice.kind, invoice.id, number=invoice.number)
    await ctx.db.commit()
    return _out(invoice, invoice.buyer["name"])


@router.post("/invoices/{invoice_id}/convert", response_model=InvoiceOut, status_code=201)
async def convert(invoice_id: str, ctx: CtxDep):
    """Turn a quote into a draft invoice."""
    quote = await fetch(ctx, Invoice, invoice_id, "Quote")
    if quote.kind != "quote" or quote.status not in {"issued", "accepted"}:
        raise HTTPException(409, "Only an issued quote can be converted")
    if await ctx.db.scalar(select(Invoice.id).where(Invoice.source_quote_id == quote.id, Invoice.status != "cancelled")):
        raise HTTPException(409, "This quote already has an invoice")
    invoice = Invoice(kind="invoice", contact_id=quote.contact_id, deal_id=quote.deal_id, lines=quote.lines,
                      place_of_supply=quote.place_of_supply, currency=quote.currency, notes=quote.notes,
                      source_quote_id=quote.id, share_token=new_token(), status="draft", paid_minor=0)  # fmt: skip
    contact = await ctx.db.get(Contact, quote.contact_id)
    records.price_invoice(ctx.org, contact, invoice)
    quote.status = "accepted"
    ctx.db.add(invoice)
    await ctx.db.commit()
    return _out(invoice, contact.name)
