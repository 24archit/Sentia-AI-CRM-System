from datetime import date, datetime

from sqlalchemy import JSON, Float, ForeignKey, Index, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, Record, Tenant

# Money is stored as integer minor units (paise, cents). Never as floats.


def fk(target: str, ondelete: str = "SET NULL", **kw):
    return mapped_column(String(32), ForeignKey(target, ondelete=ondelete), **kw)


class Org(Record, Base):
    __tablename__ = "orgs"
    name: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    industry: Mapped[str] = mapped_column(String(40), default="other")
    country: Mapped[str] = mapped_column(String(2), default="IN")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    gstin: Mapped[str | None] = mapped_column(String(15))
    state_code: Mapped[str | None] = mapped_column(String(2))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(254))
    upi_id: Mapped[str | None] = mapped_column(String(100))
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    monthly_token_limit: Mapped[int] = mapped_column(default=2_000_000)
    hook_key_hash: Mapped[str | None] = mapped_column(String(64), unique=True)


class User(Tenant, Base):
    __tablename__ = "users"
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    phone: Mapped[str | None] = mapped_column(String(20), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="staff")
    active: Mapped[bool] = mapped_column(default=True)


class RefreshToken(Tenant, Base):
    __tablename__ = "refresh_tokens"
    user_id: Mapped[str] = fk("users.id", "CASCADE", index=True)
    family: Mapped[str] = mapped_column(String(32), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Invite(Tenant, Base):
    """A one-time link: to join the team, or (with user_id) to choose a new password."""

    __tablename__ = "invites"
    user_id: Mapped[str | None] = fk("users.id", "CASCADE", nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Contact(Tenant, Base):
    __tablename__ = "contacts"
    name: Mapped[str] = mapped_column(String(160))
    company: Mapped[str | None] = mapped_column(String(160))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(254))
    gstin: Mapped[str | None] = mapped_column(String(15))
    state_code: Mapped[str | None] = mapped_column(String(2))
    address: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(60), default="manual")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    custom: Mapped[dict] = mapped_column(JSON, default=dict)
    notes: Mapped[str | None] = mapped_column(Text)
    # DPDP Act: record when the person agreed to be contacted, and how.
    consent_at: Mapped[datetime | None]
    consent_source: Mapped[str | None] = mapped_column(String(120))
    owner_id: Mapped[str | None] = fk("users.id")
    __table_args__ = (
        Index("ix_contacts_org_phone", "org_id", "phone"),
        Index("ix_contacts_org_email", "org_id", "email"),
    )


class Deal(Tenant, Base):
    __tablename__ = "deals"
    title: Mapped[str] = mapped_column(String(200))
    contact_id: Mapped[str] = fk("contacts.id", "CASCADE", index=True)
    stage: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | won | lost
    value_minor: Mapped[int] = mapped_column(default=0)
    expected_close: Mapped[date | None]
    lost_reason: Mapped[str | None] = mapped_column(String(200))
    custom: Mapped[dict] = mapped_column(JSON, default=dict)
    owner_id: Mapped[str | None] = fk("users.id")
    stage_changed_at: Mapped[datetime]
    last_activity_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]
    __table_args__ = (Index("ix_deals_org_status_stage", "org_id", "status", "stage"),)


class Activity(Tenant, Base):
    __tablename__ = "activities"
    kind: Mapped[str] = mapped_column(String(16))  # note call meeting whatsapp email task system
    title: Mapped[str] = mapped_column(String(240))
    body: Mapped[str | None] = mapped_column(Text)
    contact_id: Mapped[str | None] = fk("contacts.id", "CASCADE", index=True)
    deal_id: Mapped[str | None] = fk("deals.id", "CASCADE", index=True)
    due_at: Mapped[datetime | None]
    done_at: Mapped[datetime | None]
    assignee_id: Mapped[str | None] = fk("users.id")
    created_by: Mapped[str] = mapped_column(String(80), default="system")
    __table_args__ = (Index("ix_activities_org_due", "org_id", "done_at", "due_at"),)


class Product(Tenant, Base):
    __tablename__ = "products"
    name: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str | None] = mapped_column(String(60))
    description: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(10), default="goods")  # goods | service
    hsn: Mapped[str | None] = mapped_column(String(10))  # HSN or SAC
    unit: Mapped[str] = mapped_column(String(20), default="pcs")
    price_minor: Mapped[int] = mapped_column(default=0)
    gst_rate: Mapped[float] = mapped_column(Float, default=18.0)
    stock: Mapped[int | None]
    active: Mapped[bool] = mapped_column(default=True)
    __table_args__ = (UniqueConstraint("org_id", "sku"),)


class Counter(Tenant, Base):
    __tablename__ = "counters"
    key: Mapped[str] = mapped_column(String(40))
    value: Mapped[int] = mapped_column(default=0)
    __table_args__ = (UniqueConstraint("org_id", "key"),)


class Invoice(Tenant, Base):
    __tablename__ = "invoices"
    kind: Mapped[str] = mapped_column(String(10))  # quote | invoice
    # Assigned when issued, so drafts never leave gaps in the GST series.
    number: Mapped[str | None] = mapped_column(String(24))
    # draft | issued | accepted | paid | cancelled
    status: Mapped[str] = mapped_column(String(12), default="draft")
    contact_id: Mapped[str] = fk("contacts.id", "RESTRICT", index=True)
    deal_id: Mapped[str | None] = fk("deals.id")
    source_quote_id: Mapped[str | None] = mapped_column(String(32))
    issue_date: Mapped[date | None]
    due_date: Mapped[date | None]
    place_of_supply: Mapped[str | None] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    lines: Mapped[list] = mapped_column(JSON)
    seller: Mapped[dict] = mapped_column(JSON, default=dict)  # frozen at issue
    buyer: Mapped[dict] = mapped_column(JSON, default=dict)  # frozen at issue
    subtotal_minor: Mapped[int] = mapped_column(default=0)
    cgst_minor: Mapped[int] = mapped_column(default=0)
    sgst_minor: Mapped[int] = mapped_column(default=0)
    igst_minor: Mapped[int] = mapped_column(default=0)
    total_minor: Mapped[int] = mapped_column(default=0)
    paid_minor: Mapped[int] = mapped_column(default=0)
    notes: Mapped[str | None] = mapped_column(Text)
    share_token: Mapped[str] = mapped_column(String(64), unique=True)
    __table_args__ = (
        UniqueConstraint("org_id", "kind", "number"),
        Index("ix_invoices_org_kind_status", "org_id", "kind", "status"),
    )


class Payment(Tenant, Base):
    __tablename__ = "payments"
    invoice_id: Mapped[str] = fk("invoices.id", "RESTRICT", index=True)
    amount_minor: Mapped[int]
    method: Mapped[str] = mapped_column(String(20))
    reference: Mapped[str | None] = mapped_column(String(120))
    paid_on: Mapped[date]
    recorded_by: Mapped[str | None] = fk("users.id")


class Ticket(Tenant, Base):
    __tablename__ = "tickets"
    number: Mapped[int]
    subject: Mapped[str] = mapped_column(String(240))
    contact_id: Mapped[str | None] = fk("contacts.id", index=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open pending resolved
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    category: Mapped[str | None] = mapped_column(String(60))
    sentiment: Mapped[str | None] = mapped_column(String(12))
    language: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(20), default="manual")
    triage: Mapped[str] = mapped_column(String(10), default="pending")  # pending ai rules failed
    duplicate_of: Mapped[str | None] = mapped_column(String(32))
    assignee_id: Mapped[str | None] = fk("users.id")
    due_at: Mapped[datetime | None]
    first_response_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    track_token: Mapped[str] = mapped_column(String(64), unique=True)
    __table_args__ = (
        UniqueConstraint("org_id", "number"),
        Index("ix_tickets_org_status", "org_id", "status"),
    )


class TicketMessage(Tenant, Base):
    __tablename__ = "ticket_messages"
    ticket_id: Mapped[str] = fk("tickets.id", "CASCADE", index=True)
    author: Mapped[str] = mapped_column(String(10))  # customer | team
    author_name: Mapped[str | None] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)
    internal: Mapped[bool] = mapped_column(default=False)
    ai_drafted: Mapped[bool] = mapped_column(default=False)


class Document(Tenant, Base):
    __tablename__ = "documents"
    title: Mapped[str] = mapped_column(String(240))
    source: Mapped[str] = mapped_column(String(12))  # upload url generated live answer
    source_url: Mapped[str | None] = mapped_column(String(2000))
    filename: Mapped[str | None] = mapped_column(String(255))
    mime: Mapped[str | None] = mapped_column(String(120))
    # draft | queued | processing | ready | failed
    status: Mapped[str] = mapped_column(String(12), default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    # Only "customer" documents may be quoted in replies that leave the company.
    visibility: Mapped[str] = mapped_column(String(10), default="internal")
    version: Mapped[int] = mapped_column(default=0)
    source_hash: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[str | None] = mapped_column(Text)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    sync_hours: Mapped[int | None]
    next_sync_at: Mapped[datetime | None] = mapped_column(index=True)
    synced_at: Mapped[datetime | None]


class DocumentFile(Tenant, Base):
    __tablename__ = "document_files"
    document_id: Mapped[str] = fk("documents.id", "CASCADE", unique=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Chunk(Tenant, Base):
    __tablename__ = "chunks"
    document_id: Mapped[str] = fk("documents.id", "CASCADE", index=True)
    ordinal: Mapped[int]
    kind: Mapped[str] = mapped_column(String(8), default="text")  # text | table
    heading: Mapped[str | None] = mapped_column(String(500))
    page: Mapped[int | None]
    text: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))


class Conversation(Tenant, Base):
    __tablename__ = "conversations"
    user_id: Mapped[str] = fk("users.id", "CASCADE", index=True)
    title: Mapped[str] = mapped_column(String(160))


class ChatMessage(Tenant, Base):
    __tablename__ = "chat_messages"
    conversation_id: Mapped[str] = fk("conversations.id", "CASCADE", index=True)
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    # complete | stopped | failed
    status: Mapped[str] = mapped_column(String(10), default="complete")
    citations: Mapped[list] = mapped_column(JSON, default=list)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    run_id: Mapped[str | None] = mapped_column(String(32))
    rating: Mapped[int | None]  # 1 | -1
    correction: Mapped[str | None] = mapped_column(Text)


class AgentRun(Tenant, Base):
    __tablename__ = "agent_runs"
    agent: Mapped[str] = mapped_column(String(40))
    trigger: Mapped[str] = mapped_column(String(20))  # chat | event | schedule | user
    status: Mapped[str] = mapped_column(String(10), default="running")  # running ok failed stopped
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int | None]
    first_token_ms: Mapped[int | None]
    steps: Mapped[list] = mapped_column(JSON, default=list)
    ref: Mapped[str | None] = mapped_column(String(80))
    top_score: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_agent_runs_org_created", "org_id", "created_at"),)


class Approval(Tenant, Base):
    __tablename__ = "approvals"
    action: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(240))
    reason: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSON)
    # Hash of the exact payload a person saw; a stale screen cannot approve new text.
    payload_hash: Mapped[str] = mapped_column(String(64))
    agent: Mapped[str] = mapped_column(String(40))
    run_id: Mapped[str | None] = mapped_column(String(32))
    requested_by: Mapped[str | None] = fk("users.id")
    # pending | executing | done | rejected | failed | expired
    status: Mapped[str] = mapped_column(String(10), default="pending")
    edited: Mapped[bool] = mapped_column(default=False)
    automatic: Mapped[bool] = mapped_column(default=False)
    decided_by: Mapped[str | None] = fk("users.id")
    decided_at: Mapped[datetime | None]
    result: Mapped[dict | None] = mapped_column(JSON)
    dedupe_key: Mapped[str | None] = mapped_column(String(120))
    expires_at: Mapped[datetime]
    __table_args__ = (Index("ix_approvals_org_status", "org_id", "status"),)


class KnowledgeGap(Tenant, Base):
    __tablename__ = "knowledge_gaps"
    question: Mapped[str] = mapped_column(Text)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    count: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | answered | dismissed
    question_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (UniqueConstraint("org_id", "question_hash"),)


class EvalCase(Tenant, Base):
    __tablename__ = "eval_cases"
    question: Mapped[str] = mapped_column(Text)
    document_id: Mapped[str | None] = fk("documents.id", "CASCADE")
    must_contain: Mapped[str | None] = mapped_column(String(300))


class EvalRun(Tenant, Base):
    __tablename__ = "eval_runs"
    cases: Mapped[int]
    hit_at_1: Mapped[float] = mapped_column(Float)
    hit_at_5: Mapped[float] = mapped_column(Float)
    mrr: Mapped[float] = mapped_column(Float)
    results: Mapped[list] = mapped_column(JSON)


class AuditLog(Tenant, Base):
    __tablename__ = "audit_logs"
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (Index("ix_audit_org_created", "org_id", "created_at"),)


class Job(Record, Base):
    """Durable queue. Not a Tenant model: the worker claims across organisations."""

    __tablename__ = "jobs"
    org_id: Mapped[str | None] = mapped_column(String(32), index=True)
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued running done failed
    run_at: Mapped[datetime]
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=5)
    locked_until: Mapped[datetime | None]
    # Unique while the job is live; cleared when it starts so new work can queue.
    dedupe_key: Mapped[str | None] = mapped_column(String(160), unique=True)
    last_error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_jobs_status_run_at", "status", "run_at"),)


class RateCounter(Base):
    __tablename__ = "rate_counters"
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    window: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    count: Mapped[int] = mapped_column(default=0)
