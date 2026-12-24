import re
import secrets
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..db import new_id, now, session_scope
from ..deps import AdminCtx, CtxDep, client_ip, limit
from ..models import Invite, Org, RefreshToken, User
from ..security import (
    ROLES,
    access_token,
    digest,
    find_login,
    hash_password,
    issue_refresh,
    new_token,
    verify_password,
)  # fmt: skip
from ..services.gst import STATES
from ..services.industries import INDUSTRIES, org_defaults
from ..services.records import normalize_email, normalize_phone
from .schemas import (
    AcceptInvite,
    ChangePassword,
    InviteIn,
    Login,
    MemberPatch,
    OrgOut,
    OrgPatch,
    Refresh,
    ResetPassword,
    Signup,
    UserOut,
)  # fmt: skip

router = APIRouter()


def _login_fields(login: str, country: str) -> dict:
    return {"email": normalize_email(login)} if "@" in login else {"phone": normalize_phone(login, country)}


def _session(user: User, org: Org, refresh: str) -> dict:
    return {"access_token": access_token(user), "refresh_token": refresh,
            "user": UserOut.model_validate(user), "org": OrgOut.model_validate(org),
            "ai_enabled": get_settings().ai_enabled}  # fmt: skip


@router.get("/meta")
async def meta():
    return {
        "industries": [{"key": k, "label": v["label"]} for k, v in INDUSTRIES.items()],
        "states": [{"code": k, "name": v} for k, v in STATES.items()],
    }


@router.post("/auth/signup", status_code=201)
async def signup(body: Signup, request: Request):
    await limit(f"signup:{client_ip(request)}", 10, 3600)
    login = _login_fields(body.login, body.country)
    slug = re.sub(r"[^a-z0-9]+", "-", body.business_name.lower()).strip("-")[:50] or "business"
    async with session_scope(system=True) as db:
        org = Org(id=new_id(), name=body.business_name, slug=f"{slug}-{secrets.token_hex(3)}",
                  industry=body.industry, country=body.country, currency=body.currency,
                  settings=org_defaults(body.industry),
                  monthly_token_limit=get_settings().default_monthly_token_limit)  # fmt: skip
        db.add(org)
        await db.flush()
        user = User(org_id=org.id, name=body.name, role="owner", active=True,
                    password_hash=hash_password(body.password), **login)  # fmt: skip
        db.add(user)
        try:
            await db.flush()
        except IntegrityError:
            raise HTTPException(409, "An account with this phone or email already exists") from None
        refresh = await issue_refresh(db, user)
        await db.commit()
        return _session(user, org, refresh)


@router.post("/auth/login")
async def login(body: Login, request: Request):
    identifier = body.login.strip().lower()
    await limit(f"login-ip:{client_ip(request)}", 30, 900)
    async with session_scope(system=True) as db:
        user = None
        try:
            fields = _login_fields(identifier, "IN")
            identifier = next(iter(fields.values())) or identifier
            user = await find_login(db, identifier)
        except ValueError:
            pass
        await limit(f"login:{digest(identifier)}", 10, 900)
        if not verify_password(body.password, user.password_hash if user else None) or not user.active:
            raise HTTPException(401, "Wrong phone, email or password")
        org = await db.get(Org, user.org_id)
        refresh = await issue_refresh(db, user)
        await db.commit()
        return _session(user, org, refresh)


@router.post("/auth/refresh")
async def refresh(body: Refresh):
    failed = HTTPException(401, "Please sign in again")
    async with session_scope(system=True) as db:
        row = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == digest(body.refresh_token)))
        if row is None or row.expires_at < now():
            raise failed
        if row.used_at:
            # A minute of grace covers a lost response or two tabs; later reuse means theft.
            if row.used_at < now() - timedelta(minutes=1):
                await db.execute(delete(RefreshToken).where(RefreshToken.family == row.family))
                await db.commit()
                raise failed
        user = await db.get(User, row.user_id)
        if not user or not user.active:
            raise failed
        row.used_at = row.used_at or now()
        org = await db.get(Org, user.org_id)
        token = await issue_refresh(db, user, row.family)
        await db.commit()
        return _session(user, org, token)


@router.post("/auth/logout", status_code=204)
async def logout(body: Refresh):
    async with session_scope(system=True) as db:
        family = await db.scalar(
            select(RefreshToken.family).where(RefreshToken.token_hash == digest(body.refresh_token)))  # fmt: skip
        if family:
            await db.execute(delete(RefreshToken).where(RefreshToken.family == family))
            await db.commit()


@router.post("/auth/password")
async def change_password(body: ChangePassword, ctx: CtxDep):
    await limit(f"password:{ctx.user.id}", 10, 900)
    if not verify_password(body.current, ctx.user.password_hash):
        raise HTTPException(400, "Current password is wrong")
    ctx.user.password_hash = hash_password(body.new)
    await ctx.db.execute(delete(RefreshToken).where(RefreshToken.user_id == ctx.user.id))
    ctx.audit("user.password_changed", "user", ctx.user.id)
    token = await issue_refresh(ctx.db, ctx.user)  # this device stays signed in, others do not
    await ctx.db.commit()
    return _session(ctx.user, ctx.org, token)


async def reset_link(db, user: User) -> str:
    """The caller commits, and has checked who may do this."""
    raw = new_token()
    db.add(Invite(org_id=user.org_id, user_id=user.id, name=user.name, role=user.role,
                  token_hash=digest(raw), expires_at=now() + timedelta(days=1)))  # fmt: skip
    return f"{get_settings().app_url}/reset/{raw}"


@router.post("/auth/reset")
async def reset_password(body: ResetPassword, request: Request):
    await limit(f"invite:{client_ip(request)}", 20, 3600)
    async with session_scope(system=True) as db:
        row = await db.scalar(
            update(Invite)
            .where(Invite.token_hash == digest(body.token), Invite.used_at.is_(None),
                   Invite.expires_at > now(), Invite.user_id.is_not(None))
            .values(used_at=now()).returning(Invite)
        )  # fmt: skip
        user = await db.get(User, row.user_id) if row else None
        if user is None or not user.active:
            raise HTTPException(400, "This link has expired or was already used")
        user.password_hash = hash_password(body.password)
        await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
        org = await db.get(Org, user.org_id)
        token = await issue_refresh(db, user)
        await db.commit()
        return _session(user, org, token)


@router.get("/me")
async def me(ctx: CtxDep):
    return {"user": UserOut.model_validate(ctx.user), "org": OrgOut.model_validate(ctx.org),
            "ai_enabled": get_settings().ai_enabled}  # fmt: skip


# --- Organisation and team


@router.patch("/org", response_model=OrgOut)
async def update_org(body: OrgPatch, ctx: AdminCtx):
    data = body.model_dump(exclude_unset=True)
    settings = data.pop("settings", None)
    if data.get("name", "") is None:
        raise HTTPException(422, "Name is required")
    if "phone" in data:
        data["phone"] = normalize_phone(data["phone"], ctx.org.country)
    if "email" in data:
        data["email"] = normalize_email(data["email"])
    if data.get("gstin"):
        data["state_code"] = data["gstin"][:2]  # the first two digits are the state
    for key, value in data.items():
        setattr(ctx.org, key, value)
    if settings:
        ctx.org.settings = {**ctx.org.settings, **{k: v for k, v in settings.items() if v is not None}}
    ctx.audit("org.updated", "org", ctx.org.id, fields=[*data, *(settings or {})])
    await ctx.db.commit()
    return ctx.org


@router.post("/org/hook-key")
async def rotate_hook_key(ctx: AdminCtx):
    raw = new_token()
    ctx.org.hook_key_hash = digest(raw)
    ctx.audit("org.hook_key_rotated", "org", ctx.org.id)
    await ctx.db.commit()
    return {"key": raw}


@router.get("/team", response_model=list[UserOut])
async def team(ctx: CtxDep):
    return (await ctx.db.scalars(select(User).order_by(User.id))).all()


@router.post("/team/invites", status_code=201)
async def invite(body: InviteIn, ctx: AdminCtx):
    raw = new_token()
    ctx.db.add(Invite(name=body.name, role=body.role, token_hash=digest(raw),
                      expires_at=now() + timedelta(days=7)))  # fmt: skip
    ctx.audit("team.invited", data_role=body.role)
    await ctx.db.commit()
    return {"url": f"{get_settings().app_url}/join/{raw}"}


@router.post("/auth/accept-invite", status_code=201)
async def accept_invite(body: AcceptInvite, request: Request):
    await limit(f"invite:{client_ip(request)}", 20, 3600)
    async with session_scope(system=True) as db:
        row = await db.scalar(
            update(Invite)
            .where(Invite.token_hash == digest(body.token), Invite.used_at.is_(None),
                   Invite.expires_at > now(), Invite.user_id.is_(None))
            .values(used_at=now()).returning(Invite)
        )  # fmt: skip
        if row is None:
            raise HTTPException(400, "This invite link has expired or was already used")
        org = await db.get(Org, row.org_id)
        user = User(org_id=org.id, name=row.name, role=row.role, active=True,
                    password_hash=hash_password(body.password), **_login_fields(body.login, org.country))  # fmt: skip
        db.add(user)
        try:
            await db.flush()
        except IntegrityError:
            raise HTTPException(409, "An account with this phone or email already exists") from None
        refresh = await issue_refresh(db, user)
        await db.commit()
        return _session(user, org, refresh)


@router.post("/team/{user_id}/reset-link", status_code=201)
async def member_reset_link(user_id: str, ctx: AdminCtx):
    member = await ctx.db.get(User, user_id)
    if member is None:
        raise HTTPException(404, "Team member not found")
    if ROLES[member.role] >= ROLES[ctx.user.role]:  # or an admin could take over the owner's account
        raise HTTPException(403, "You can only do this for people below your role")
    url = await reset_link(ctx.db, member)
    ctx.audit("team.reset_link", "user", member.id)
    await ctx.db.commit()
    return {"url": url}


@router.patch("/team/{user_id}", response_model=UserOut)
async def update_member(user_id: str, body: MemberPatch, ctx: AdminCtx):
    member = await ctx.db.get(User, user_id)
    if member is None:
        raise HTTPException(404, "Team member not found")
    if member.role == "owner" or member.id == ctx.user.id:
        raise HTTPException(400, "The owner and your own account cannot be changed here")
    if ROLES[member.role] >= ROLES[ctx.user.role]:
        raise HTTPException(403, "You can only change people below your role")
    if body.role:
        member.role = body.role
    if body.active is not None:
        member.active = body.active
        if not body.active:
            await ctx.db.execute(delete(RefreshToken).where(RefreshToken.user_id == member.id))
    ctx.audit("team.updated", "user", member.id, role=member.role, active=member.active)
    await ctx.db.commit()
    return member
