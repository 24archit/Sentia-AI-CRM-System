"""What agents can see and propose.

Identity comes from the signed-in session, never from the model, so a prompt
hidden in a document cannot switch organisation. Reads open a tenant-scoped
session; anything that changes data goes through services.approvals.
"""

from datetime import date, timedelta

from sqlalchemy import func, or_, select

from ..db import now, session_scope
from ..models import Activity, AgentRun, Contact, Deal, Invoice, Org, Product, Ticket, TicketMessage, User
from ..services import approvals, records
from ..services.search import best_score, note_gap, search_documents

MAX_TEXT = 1500


def like(value: str) -> str:
    return "%" + value.strip().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"


class Toolbox:
    def __init__(self, org_id: str, user_id: str, run_id: str):
        self.org_id, self.user_id, self.run_id = org_id, user_id, run_id
        self.citations: list[dict] = []
        self.proposals: list[dict] = []

    def _db(self):
        return session_scope(self.org_id)

    async def _propose(self, agent: str, action: str, title: str, reason: str, payload: dict) -> dict:
        payload = {k: v for k, v in payload.items() if v not in (None, "")}
        async with self._db() as db:
            org, user = await db.get(Org, self.org_id), await db.get(User, self.user_id)
            try:
                a = await approvals.propose(db, org, action, payload, title=title, agent=agent,
                                            reason=reason, user=user, run_id=self.run_id)  # fmt: skip
            except records.RuleError as exc:
                return {"status": "rejected_by_rules", "error": str(exc)}
            await db.commit()
        self.proposals.append({"id": a.id, "title": a.title, "action": a.action, "status": a.status})
        if a.status == "done":
            return {"status": "done"}
        if a.status == "failed":
            return {"status": "failed", **(a.result or {})}
        return {"status": "waiting_for_approval",
                "note": "Not done yet. Tell the user it is ready for their approval."}  # fmt: skip

    # --- Knowledge

    async def search_knowledge(self, query: str) -> dict:
        """Search the company's own documents, policies, price lists and verified answers.

        Args:
            query: What to look for, as a full question in the user's words.
        """
        async with self._db() as db:
            hits = await search_documents(db, query)
            score = best_score(hits)
            weak = await note_gap(db, query, score)
            run = await db.get(AgentRun, self.run_id)
            if run:
                run.top_score = max(run.top_score or 0, score)
            await db.commit()
        results = []
        for hit in hits:
            number = len(self.citations) + 1
            self.citations.append(hit.citation(number))
            results.append({"cite_as": f"[{number}]", "document": hit.title, "section": hit.heading,
                            "verified_by_team": hit.verified, "text": hit.text[:MAX_TEXT]})  # fmt: skip
        return {"match": "weak: the documents may not cover this" if weak else "good", "results": results}

    # --- Sales

    async def find_contacts(self, text: str) -> dict:
        """Find customers and leads by name, company, phone or email.

        Args:
            text: Part of a name, company, phone number or email address.
        """
        p = like(text)
        async with self._db() as db:
            rows = (await db.scalars(select(Contact).where(or_(
                Contact.name.ilike(p, escape="\\"), Contact.company.ilike(p, escape="\\"),
                Contact.phone.ilike(p, escape="\\"), Contact.email.ilike(p, escape="\\"),
            )).order_by(Contact.id.desc()).limit(10))).all()  # fmt: skip
        return {"contacts": [{"contact_id": c.id, "name": c.name, "company": c.company, "phone": c.phone,
                              "email": c.email, "tags": c.tags, "source": c.source} for c in rows]}  # fmt: skip

    async def contact_history(self, contact_id: str) -> dict:
        """Everything recent about one customer: deals, activities, tickets and invoices.

        Args:
            contact_id: The id returned by find_contacts.
        """
        async with self._db() as db:
            c = await db.get(Contact, contact_id)
            if c is None:
                return {"error": "No such contact"}

            async def recent(model, n=8):
                return (await db.scalars(select(model).where(model.contact_id == contact_id)
                                         .order_by(model.id.desc()).limit(n))).all()  # fmt: skip

            deals, acts, tickets, bills = [await recent(m) for m in (Deal, Activity, Ticket, Invoice)]
        return {
            "name": c.name, "company": c.company, "notes": (c.notes or "")[:MAX_TEXT],
            "deals": [self._deal(d) for d in deals],
            "activities": [{"type": a.kind, "title": a.title, "detail": (a.body or "")[:300],
                            "on": a.created_at.date().isoformat(), "open_task": a.kind == "task" and not a.done_at}
                           for a in acts],
            "tickets": [{"ticket_id": t.id, "number": t.number, "subject": t.subject, "status": t.status}
                        for t in tickets],
            "invoices": [{"invoice_id": i.id, "type": i.kind, "number": i.number, "status": i.status,
                          "total": i.total_minor / 100, "balance": (i.total_minor - i.paid_minor) / 100}
                         for i in bills],
        }  # fmt: skip

    @staticmethod
    def _deal(d: Deal) -> dict:
        return {"deal_id": d.id, "title": d.title, "stage": d.stage, "status": d.status,
                "value": d.value_minor / 100, "days_quiet": (now() - d.last_activity_at).days,
                "expected_close": d.expected_close.isoformat() if d.expected_close else None}  # fmt: skip

    async def list_deals(self, status: str = "open", quiet_for_days: int = 0) -> dict:
        """List deals in the sales pipeline, largest first.

        Args:
            status: open, won or lost.
            quiet_for_days: Only deals with no activity for at least this many days. 0 for all.
        """
        stmt = select(Deal, Contact.name).join(Contact, Contact.id == Deal.contact_id).where(Deal.status == status)
        if quiet_for_days > 0:
            stmt = stmt.where(Deal.last_activity_at <= now() - timedelta(days=quiet_for_days))
        async with self._db() as db:
            rows = (await db.execute(stmt.order_by(Deal.value_minor.desc()).limit(25))).all()
            total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
        return {"total": total, "deals": [{**self._deal(d), "contact_id": d.contact_id, "contact": n} for d, n in rows]}

    async def find_products(self, text: str = "") -> dict:
        """Look up products or services with current price, GST rate and stock.

        Args:
            text: Part of the product name or code. Leave empty to list products.
        """
        stmt = select(Product).where(Product.active)
        if text.strip():
            p = like(text)
            stmt = stmt.where(or_(Product.name.ilike(p, escape="\\"), Product.sku.ilike(p, escape="\\")))
        async with self._db() as db:
            rows = (await db.scalars(stmt.order_by(Product.name).limit(25))).all()
        return {"products": [{"product_id": x.id, "name": x.name, "code": x.sku, "price": x.price_minor / 100,
                              "unit": x.unit, "gst_percent": x.gst_rate, "stock": x.stock} for x in rows]}  # fmt: skip

    async def propose_task(self, title: str, reason: str, due_on: str = "", contact_id: str = "",
                           deal_id: str = "") -> dict:  # fmt: skip
        """Propose a follow-up task for the user.

        Args:
            title: What has to be done.
            reason: Why it is worth doing, in one sentence.
            due_on: Due date as YYYY-MM-DD, or empty.
            contact_id: Related contact id, or empty.
            deal_id: Related deal id, or empty.
        """
        return await self._propose("sales", "create_task", title, reason, {
            "title": title, "due_on": due_on, "contact_id": contact_id, "deal_id": deal_id})  # fmt: skip

    async def propose_note(self, text: str, contact_id: str = "", deal_id: str = "") -> dict:
        """Propose saving a note on a contact or deal.

        Args:
            text: The note.
            contact_id: Related contact id, or empty.
            deal_id: Related deal id, or empty.
        """
        return await self._propose("sales", "add_note", f"Note: {text[:80]}", "", {
            "text": text, "contact_id": contact_id, "deal_id": deal_id})  # fmt: skip

    async def propose_deal_change(self, deal_id: str, reason: str, stage: str = "", status: str = "",
                                  lost_reason: str = "") -> dict:  # fmt: skip
        """Propose moving a deal to another stage, or marking it won or lost.

        Args:
            deal_id: The deal id.
            reason: Why, in one sentence.
            stage: New pipeline stage, or empty.
            status: won, lost or open, or empty to leave it.
            lost_reason: Why it was lost, or empty.
        """
        return await self._propose("sales", "move_deal", f"Move deal to {status or stage}", reason, {
            "deal_id": deal_id, "stage": stage, "status": status, "lost_reason": lost_reason})  # fmt: skip

    async def propose_whatsapp(self, contact_id: str, message: str, reason: str, deal_id: str = "") -> dict:
        """Draft a WhatsApp message for a customer. The user reviews and sends it.

        Args:
            contact_id: Who it is for.
            message: The complete message, in the customer's language, ready to send.
            reason: Why now, in one sentence.
            deal_id: Related deal id, or empty.
        """
        return await self._propose("sales", "send_message", "WhatsApp message", reason, {
            "contact_id": contact_id, "body": message, "deal_id": deal_id})  # fmt: skip

    async def propose_quote(self, contact_id: str, product_ids: list[str], quantities: list[float],
                            reason: str, discount_percent: float = 0, deal_id: str = "", notes: str = "") -> dict:  # fmt: skip
        """Draft a quotation. Prices and GST are taken from the catalogue automatically.

        Args:
            contact_id: The customer.
            product_ids: Product ids from find_products.
            quantities: One quantity for each product id, in the same order.
            reason: Why, in one sentence.
            discount_percent: Discount applied to every line. Only if the user asked for one.
            deal_id: Related deal id, or empty.
            notes: Terms to print on the quotation, or empty.
        """
        if len(product_ids) != len(quantities):
            return {"status": "rejected_by_rules", "error": "Give one quantity per product"}
        lines = [{"product_id": p, "qty": q, "discount_pct": discount_percent}
                 for p, q in zip(product_ids, quantities, strict=True)]  # fmt: skip
        return await self._propose("sales", "create_quote", f"Quotation with {len(lines)} item(s)", reason, {
            "contact_id": contact_id, "deal_id": deal_id, "lines": lines, "notes": notes})  # fmt: skip

    # --- Support

    async def list_tickets(self, status: str = "open", overdue_only: bool = False) -> dict:
        """List support tickets, most urgent deadline first.

        Args:
            status: open, pending or resolved.
            overdue_only: Only tickets past their response deadline.
        """
        stmt = select(Ticket).where(Ticket.status == status)
        if overdue_only:
            stmt = stmt.where(Ticket.due_at < now())
        async with self._db() as db:
            rows = (await db.scalars(stmt.order_by(Ticket.due_at).limit(20))).all()
        return {"tickets": [{"ticket_id": t.id, "number": t.number, "subject": t.subject, "priority": t.priority,
                             "category": t.category, "sentiment": t.sentiment, "summary": t.summary,
                             "overdue": bool(t.status == "open" and t.due_at and t.due_at < now())} for t in rows]}  # fmt: skip

    async def read_ticket(self, number: int) -> dict:
        """Read one support ticket with its conversation.

        Args:
            number: The ticket number people use, for example 12.
        """
        async with self._db() as db:
            t = await db.scalar(select(Ticket).where(Ticket.number == number))
            if t is None:
                return {"error": "No such ticket"}
            messages = (await db.scalars(select(TicketMessage).where(TicketMessage.ticket_id == t.id)
                                         .order_by(TicketMessage.id.desc()).limit(15))).all()  # fmt: skip
        return {"ticket_id": t.id, "subject": t.subject, "status": t.status, "contact_id": t.contact_id,
                "messages": [{"from": m.author, "internal": m.internal, "text": m.body[:MAX_TEXT]}
                             for m in reversed(messages)]}  # fmt: skip

    async def propose_ticket_reply(self, ticket_id: str, reply: str, reason: str, resolve: bool = False) -> dict:
        """Draft a reply to a customer's ticket. It is sent only after approval.

        Args:
            ticket_id: The ticket id.
            reply: The complete reply in the customer's language.
            reason: What the reply is based on, in one sentence.
            resolve: True to also close the ticket.
        """
        return await self._propose("support", "reply_ticket", "Reply to ticket", reason, {
            "ticket_id": ticket_id, "body": reply, "resolve": resolve})  # fmt: skip

    # --- Documents and numbers

    async def propose_document(self, title: str, markdown: str, reason: str) -> dict:
        """Propose a new company document such as an SOP, policy, FAQ or proposal.

        Args:
            title: Document title.
            markdown: The complete document in Markdown.
            reason: Why it is useful, in one sentence.
        """
        return await self._propose("writer", "publish_document", title, reason,
                                   {"title": title, "markdown": markdown})  # fmt: skip

    async def business_numbers(self, days: int = 30) -> dict:
        """Sales, collection and support numbers for a recent period.

        Args:
            days: How many days back to look, from 1 to 365.
        """
        from ..services.metrics import business_summary

        async with self._db() as db:
            org = await db.get(Org, self.org_id)
            return await business_summary(db, org, max(1, min(days, 365)), major_units=True)

    async def overdue_invoices(self) -> dict:
        """List unpaid invoices past their due date, oldest first."""
        async with self._db() as db:
            rows = (await db.execute(
                select(Invoice, Contact.name).join(Contact, Contact.id == Invoice.contact_id)
                .where(Invoice.kind == "invoice", Invoice.status == "issued", Invoice.due_date < date.today())
                .order_by(Invoice.due_date).limit(25))).all()  # fmt: skip
        return {"invoices": [{"invoice_id": i.id, "number": i.number, "contact_id": i.contact_id, "contact": n,
                              "balance": (i.total_minor - i.paid_minor) / 100, "currency": i.currency,
                              "days_overdue": (date.today() - i.due_date).days} for i, n in rows]}  # fmt: skip
