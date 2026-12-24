import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from ..services.gst import STATES, validate_gstin
from ..services.industries import INDUSTRIES

CURRENCIES = Literal["INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD"]
Role = Literal["staff", "manager", "admin"]


def _blank(v):
    return None if isinstance(v, str) and not v.strip() else v


def _state(v):
    if v is not None and v not in STATES:
        raise ValueError("Unknown state code")
    return v


OptStr = Annotated[str | None, BeforeValidator(_blank)]
Gstin = Annotated[str | None, BeforeValidator(lambda v: validate_gstin(v) if _blank(v) else None)]
StateCode = Annotated[str | None, BeforeValidator(lambda v: _state(_blank(v)))]
Money = Annotated[int, Field(ge=0, le=10**13)]
Custom = Annotated[dict[str, str | int | float | bool | None], Field(max_length=40)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Accounts


class Signup(In):
    business_name: str = Field(min_length=2, max_length=160)
    industry: str
    country: str = Field(default="IN", pattern="^[A-Z]{2}$")
    currency: CURRENCIES = "INR"
    name: str = Field(min_length=2, max_length=120)
    login: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("industry")
    @classmethod
    def _known(cls, v):
        if v not in INDUSTRIES:
            raise ValueError("Unknown industry")
        return v


class Login(In):
    login: str = Field(max_length=254)
    password: str = Field(max_length=128)


class Refresh(In):
    refresh_token: str = Field(max_length=100)


class ChangePassword(In):
    current: str = Field(max_length=128)
    new: str = Field(min_length=10, max_length=128)


class InviteIn(In):
    name: str = Field(min_length=2, max_length=120)
    role: Role


class ResetPassword(In):
    token: str = Field(max_length=100)
    password: str = Field(min_length=10, max_length=128)


class AcceptInvite(In):
    token: str = Field(max_length=100)
    login: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=128)


class MemberPatch(In):
    role: Role | None = None
    active: bool | None = None


class UserOut(Out):
    id: str
    name: str
    email: str | None
    phone: str | None
    role: str
    active: bool


class OrgOut(Out):
    id: str
    name: str
    slug: str
    industry: str
    country: str
    currency: str
    gstin: str | None
    state_code: str | None
    address: str | None
    phone: str | None
    email: str | None
    upi_id: str | None
    settings: dict
    monthly_token_limit: int


class DealField(In):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=60)
    type: Literal["text", "number", "date", "select"] = "text"
    options: list[str] | None = Field(default=None, max_length=50)


class OrgSettings(In):
    stages: list[str] | None = Field(default=None, min_length=1, max_length=15)
    deal_fields: list[DealField] | None = Field(default=None, max_length=30)
    ticket_categories: list[str] | None = Field(default=None, min_length=1, max_length=30)
    sla_hours: dict[Literal["urgent", "high", "normal", "low"], Annotated[int, Field(ge=1, le=720)]] | None = None
    follow_up_days: int | None = Field(default=None, ge=1, le=90)
    autonomy: dict[Literal["create_task", "add_note", "move_deal"], Literal["ask", "auto"]] | None = None

    @field_validator("stages", "ticket_categories")
    @classmethod
    def _names(cls, v):
        if v is not None:
            v = [re.sub(r"\s+", " ", s).strip()[:60] for s in v]
            if any(not s for s in v) or len({s.lower() for s in v}) != len(v):
                raise ValueError("Names must be unique and not empty")
        return v


class OrgPatch(In):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    gstin: Gstin = None
    state_code: StateCode = None
    address: OptStr = Field(default=None, max_length=500)
    phone: OptStr = None
    email: OptStr = None
    upi_id: Annotated[str | None, BeforeValidator(_blank)] = Field(
        default=None, pattern=r"^[A-Za-z0-9._\-]+@[A-Za-z]+$", max_length=100)  # fmt: skip
    settings: OrgSettings | None = None


# --- CRM records


class ContactIn(In):
    name: str = Field(min_length=1, max_length=160)
    company: OptStr = Field(default=None, max_length=160)
    phone: OptStr = None
    email: OptStr = None
    gstin: Gstin = None
    state_code: StateCode = None
    address: OptStr = Field(default=None, max_length=500)
    source: str = Field(default="manual", max_length=60)
    tags: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(default=[], max_length=20)
    custom: Custom = {}
    notes: OptStr = Field(default=None, max_length=5000)
    consent: bool | None = None


class ContactOut(Out):
    id: str
    name: str
    company: str | None
    phone: str | None
    email: str | None
    gstin: str | None
    state_code: str | None
    address: str | None
    source: str
    tags: list
    custom: dict
    notes: str | None
    consent_at: datetime | None
    created_at: datetime


class DealIn(In):
    title: str = Field(min_length=1, max_length=200)
    contact_id: str
    stage: str | None = None
    value_minor: Money = 0
    expected_close: date | None = None
    custom: Custom = {}
    owner_id: str | None = None


class DealPatch(In):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    stage: str | None = None
    status: Literal["open", "won", "lost"] | None = None
    lost_reason: str | None = Field(default=None, max_length=200)
    value_minor: Money | None = None
    expected_close: date | None = None
    custom: Custom | None = None
    owner_id: str | None = None


class DealOut(Out):
    id: str
    title: str
    contact_id: str
    stage: str
    status: str
    value_minor: int
    expected_close: date | None
    lost_reason: str | None
    custom: dict
    owner_id: str | None
    last_activity_at: datetime
    created_at: datetime
    contact_name: str | None = None
    score: int = 0
    reasons: list[dict] = []


class ActivityIn(In):
    kind: Literal["note", "call", "meeting", "whatsapp", "email", "task"]
    title: str = Field(min_length=1, max_length=240)
    body: OptStr = Field(default=None, max_length=5000)
    contact_id: str | None = None
    deal_id: str | None = None
    due_at: datetime | None = None
    assignee_id: str | None = None


class ActivityPatch(In):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    body: str | None = Field(default=None, max_length=5000)
    due_at: datetime | None = None
    done: bool | None = None
    assignee_id: str | None = None


class ActivityOut(Out):
    id: str
    kind: str
    title: str
    body: str | None
    contact_id: str | None
    deal_id: str | None
    due_at: datetime | None
    done_at: datetime | None
    assignee_id: str | None
    created_by: str
    created_at: datetime


class ProductIn(In):
    name: str = Field(min_length=1, max_length=200)
    sku: OptStr = Field(default=None, max_length=60)
    description: OptStr = Field(default=None, max_length=2000)
    kind: Literal["goods", "service"] = "goods"
    hsn: Annotated[str | None, BeforeValidator(_blank)] = Field(default=None, pattern=r"^\d{4,8}$")
    unit: str = Field(default="pcs", min_length=1, max_length=20)
    price_minor: Money
    gst_rate: float = Field(default=18, ge=0, le=100)
    stock: int | None = Field(default=None, ge=0, le=10**9)
    active: bool = True


class ProductOut(Out):
    id: str
    name: str
    sku: str | None
    description: str | None
    kind: str
    hsn: str | None
    unit: str
    price_minor: int
    gst_rate: float
    stock: int | None
    active: bool


class LineIn(In):
    product_id: str | None = None
    name: str = Field(min_length=1, max_length=200)
    hsn: Annotated[str | None, BeforeValidator(_blank)] = Field(default=None, pattern=r"^\d{4,8}$")
    unit: str = Field(default="pcs", max_length=20)
    qty: float = Field(gt=0, le=1_000_000)
    rate_minor: Money
    discount_pct: float = Field(default=0, ge=0, le=100)
    gst_rate: float = Field(default=0, ge=0, le=100)


class InvoiceIn(In):
    kind: Literal["quote", "invoice"]
    contact_id: str
    deal_id: str | None = None
    place_of_supply: StateCode = None
    due_date: date | None = None
    lines: list[LineIn] = Field(min_length=1, max_length=200)
    notes: OptStr = Field(default=None, max_length=2000)


class PaymentIn(In):
    amount_minor: int = Field(gt=0, le=10**13)
    method: Literal["upi", "cash", "bank", "card", "cheque", "other"]
    reference: OptStr = Field(default=None, max_length=120)
    paid_on: date


class InvoiceOut(Out):
    id: str
    kind: str
    number: str | None
    status: str
    contact_id: str
    deal_id: str | None
    issue_date: date | None
    due_date: date | None
    place_of_supply: str | None
    currency: str
    lines: list
    seller: dict
    buyer: dict
    subtotal_minor: int
    cgst_minor: int
    sgst_minor: int
    igst_minor: int
    total_minor: int
    paid_minor: int
    notes: str | None
    share_token: str
    created_at: datetime
    contact_name: str | None = None


# --- Support


class TicketIn(In):
    subject: str = Field(min_length=2, max_length=240)
    body: str = Field(min_length=2, max_length=10_000)
    contact_id: str | None = None
    channel: Literal["manual", "phone", "whatsapp", "email", "walk-in"] = "manual"
    priority: Literal["urgent", "high", "normal", "low"] = "normal"


class TicketPatch(In):
    status: Literal["open", "pending", "resolved"] | None = None
    priority: Literal["urgent", "high", "normal", "low"] | None = None
    category: str | None = Field(default=None, max_length=60)
    assignee_id: str | None = None


class ReplyIn(In):
    body: str = Field(min_length=1, max_length=10_000)
    internal: bool = False


class MessageOut(Out):
    id: str
    author: str
    author_name: str | None
    body: str
    internal: bool
    ai_drafted: bool
    created_at: datetime


class TicketOut(Out):
    id: str
    number: int
    subject: str
    contact_id: str | None
    status: str
    priority: str
    category: str | None
    sentiment: str | None
    language: str | None
    summary: str | None
    channel: str
    triage: str
    duplicate_of: str | None
    assignee_id: str | None
    due_at: datetime | None
    first_response_at: datetime | None
    resolved_at: datetime | None
    track_token: str
    created_at: datetime
    contact_name: str | None = None


# --- Knowledge and AI


class UrlIn(In):
    url: str = Field(max_length=2000)
    title: OptStr = Field(default=None, max_length=240)
    sync_hours: Literal[6, 24, 168] | None = 24
    visibility: Literal["internal", "customer"] = "internal"


class GenerateIn(In):
    kind: str = Field(max_length=40)
    title: str = Field(min_length=2, max_length=240)
    instructions: str = Field(default="", max_length=4000)
    contact_id: str | None = None
    deal_id: str | None = None


class DocumentPatch(In):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    content: str | None = Field(default=None, max_length=300_000)
    visibility: Literal["internal", "customer"] | None = None
    sync_hours: Literal[6, 24, 168] | None = None


class DocumentOut(Out):
    id: str
    title: str
    source: str
    source_url: str | None
    filename: str | None
    status: str
    error: str | None
    visibility: str
    version: int
    stats: dict
    sync_hours: int | None
    synced_at: datetime | None
    next_sync_at: datetime | None
    updated_at: datetime


class AnswerIn(In):
    question: str = Field(min_length=3, max_length=1000)
    answer: str = Field(min_length=3, max_length=10_000)
    visibility: Literal["internal", "customer"] = "internal"


class ChatIn(In):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: str | None = None


class RateIn(In):
    rating: Literal[1, -1]
    correction: OptStr = Field(default=None, max_length=10_000)


class ApprovalOut(Out):
    id: str
    action: str
    title: str
    reason: str | None
    payload: dict
    payload_hash: str
    agent: str
    status: str
    edited: bool
    automatic: bool
    result: dict | None
    expires_at: datetime
    decided_at: datetime | None
    created_at: datetime


class ApproveIn(In):
    payload_hash: str
    payload: dict[str, Any] | None = None


class EvalCaseIn(In):
    question: str = Field(min_length=3, max_length=1000)
    document_id: str | None = None
    must_contain: OptStr = Field(default=None, max_length=300)


# --- Public


class PublicLead(In):
    name: str = Field(min_length=2, max_length=160)
    phone: OptStr = Field(default=None, max_length=30)
    email: OptStr = Field(default=None, max_length=254)
    message: OptStr = Field(default=None, max_length=4000)
    source: str = Field(default="website", max_length=60)
    consent: bool = False
    website: str = Field(default="", max_length=200)  # honeypot: people never see this field


class PublicTicket(PublicLead):
    subject: str = Field(min_length=2, max_length=240)
    message: str = Field(min_length=2, max_length=10_000)


class PublicReply(In):
    body: str = Field(min_length=1, max_length=10_000)
