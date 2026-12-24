import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .agents import background  # noqa: F401  registers job handlers
from .api import ai, auth, billing, crm, knowledge, public, tickets
from .config import get_settings
from .db import engine, session_scope
from .services import vectors
from .services.jobs import PermanentError, run_worker
from .services.records import RuleError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("sentia")


class SecurityHeaders:
    """Plain ASGI middleware: the decorator style would buffer streaming answers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def add(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), (b"x-content-type-options", b"nosniff"),
                                      (b"referrer-policy", b"no-referrer"), (b"x-frame-options", b"DENY")]  # fmt: skip
            await send(message)

        await self.app(scope, receive, add if scope["type"] == "http" else send)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    s, stop, worker = get_settings(), asyncio.Event(), None
    warming = asyncio.create_task(vectors.warm_up())
    if s.embedded_worker:
        worker = asyncio.create_task(run_worker(stop, s.worker_concurrency))
    yield
    stop.set()
    warming.cancel()
    if worker:
        try:
            await asyncio.wait_for(worker, 20)
        except TimeoutError:
            pass  # unfinished jobs return to the queue when their lease ends
    await vectors.close()
    await engine.dispose()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Sentia CRM", version="2.0.0", lifespan=lifespan,
                  docs_url=None if s.env == "production" else "/docs", redoc_url=None,
                  openapi_url=None if s.env == "production" else "/openapi.json")  # fmt: skip
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(CORSMiddleware, allow_origins=s.origins, allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type", "X-API-Key"])  # fmt: skip

    @app.exception_handler(RuleError)
    @app.exception_handler(PermanentError)
    async def _rule(_request: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, 422)

    @app.exception_handler(Exception)
    async def _crash(_request: Request, exc: Exception):
        log.error("unhandled error", exc_info=exc)
        return JSONResponse({"detail": "Something went wrong on our side. Please try again."}, 500)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/readyz")
    async def readyz():
        async with session_scope(system=True) as db:
            await db.execute(text("SELECT 1"))
        return {"ok": True}

    for module in (auth, crm, billing, tickets, knowledge, ai, public):
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
