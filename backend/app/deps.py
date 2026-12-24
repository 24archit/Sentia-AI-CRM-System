from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import session_scope
from .models import AuditLog, Org, User
from .security import ROLES, hit, read_access_token


@dataclass
class Ctx:
    """Who is asking, with a session already locked to their organisation."""

    db: AsyncSession
    user: User
    org: Org

    def can(self, role: str) -> bool:
        return ROLES[self.user.role] >= ROLES[role]

    def audit(self, action: str, entity: str | None = None, entity_id: str | None = None, **data):
        self.db.add(AuditLog(actor=self.user.id, action=action, entity=entity,
                             entity_id=entity_id, data=data))  # fmt: skip


async def get_ctx(request: Request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    unauthorized = HTTPException(401, "Please sign in again", {"WWW-Authenticate": "Bearer"})
    if scheme.lower() != "bearer" or not token:
        raise unauthorized
    try:
        claims = read_access_token(token)
    except jwt.PyJWTError:
        raise unauthorized from None
    async with session_scope(claims["org"]) as db:
        user = await db.get(User, claims["sub"])
        org = await db.get(Org, claims["org"])
        if not user or not org or not user.active:
            raise unauthorized
        yield Ctx(db, user, org)


CtxDep = Annotated[Ctx, Depends(get_ctx)]


def require(role: str):
    async def check(ctx: CtxDep) -> Ctx:
        if not ctx.can(role):
            raise HTTPException(403, f"This needs the {role} role")
        return ctx

    return Annotated[Ctx, Depends(check)]


ManagerCtx = require("manager")
AdminCtx = require("admin")


def client_ip(request: Request) -> str:
    if get_settings().trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            # The last entry is the one our own proxy added; earlier ones can be forged.
            return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


async def limit(key: str, count: int, seconds: int):
    if not await hit(key, count, seconds):
        raise HTTPException(429, "Too many attempts. Please wait a little and try again.",
                            {"Retry-After": str(seconds)})  # fmt: skip
