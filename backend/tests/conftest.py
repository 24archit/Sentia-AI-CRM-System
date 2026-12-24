import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="sentia-test-"))
os.environ |= {
    "ENV": "test",
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL", f"sqlite+aiosqlite:///{(_tmp / 't.db').as_posix()}"),
    "QDRANT_URL": os.environ.get("TEST_QDRANT_URL", ""), "QDRANT_API_KEY": "", "QDRANT_COLLECTION": "sentia_test", "QDRANT_PATH": ":memory:", "EMBEDDER": "hash", "EMBEDDED_WORKER": "false",
    "RERANKER": "false", "OPENROUTER_API_KEY": "", "OCR_MODEL": "", "LLM_MODEL": "", "GOOGLE_API_KEY": "", "WEAK_MATCH_THRESHOLD": "0.25", "OCR_LANGUAGES": "en",
}  # fmt: skip

import subprocess
import sys

import pytest
import pytest_asyncio
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.agents import runtime
from app.config import get_settings
from app.db import session_scope
from app.main import app
from app.models import RateCounter
from app.services import jobs


@pytest.fixture(scope="session", autouse=True)
def _migrate():
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                   cwd=Path(__file__).parent.parent, env=os.environ)  # fmt: skip


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def _clean():
    async with session_scope(system=True) as db:
        await db.execute(delete(RateCounter))
        await db.execute(delete(jobs.Job))  # the database may be reused from an earlier run
        await db.commit()
    yield
    await jobs.drain()


class Client(AsyncClient):
    org: dict
    user: dict

    async def ok(self, method: str, url: str, **kw):
        r = await self.request(method, "/api" + url, **kw)
        assert r.status_code < 300, f"{method} {url} -> {r.status_code}: {r.text}"
        return r.json() if r.content else None


def new_client() -> Client:
    return Client(transport=ASGITransport(app=app), base_url="http://test")


_n = 0


async def signup(**over) -> Client:
    global _n
    _n += 1
    c = new_client()
    data = await c.ok("POST", "/auth/signup", json={
        "business_name": f"Shop {_n}", "industry": "retail", "name": "Asha", "login": f"98{os.getpid() % 10000:04d}{_n:04d}",
        "password": "a-long-password", **over})  # fmt: skip
    c.headers["Authorization"] = f"Bearer {data['access_token']}"
    c.org, c.user, c.refresh = data["org"], data["user"], data["refresh_token"]
    return c


@pytest_asyncio.fixture(loop_scope="session")
async def shop():
    return await signup()


@pytest_asyncio.fixture(loop_scope="session")
async def other():
    return await signup()


class Scripted(BaseLlm):
    """Replays model turns: a string is an answer, a (name, args) tuple is a tool call."""

    model: str = "scripted"
    turns: list = []
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.seen.append(llm_request)
        turn = self.turns.pop(0)
        if callable(turn):
            turn = turn(llm_request)
        if isinstance(turn, Exception):
            raise turn
        usage = types.GenerateContentResponseUsageMetadata(prompt_token_count=100, candidates_token_count=10)
        if isinstance(turn, tuple):
            part = types.Part(function_call=types.FunctionCall(name=turn[0], args=turn[1]))
            yield LlmResponse(content=types.Content(role="model", parts=[part]), usage_metadata=usage)
            return
        if stream:
            for word in turn.split(" "):
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=word + " ")]), partial=True)
            turn += " "
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=turn)]), usage_metadata=usage)


@pytest.fixture
def llm(monkeypatch):
    model = Scripted(turns=[], seen=[])
    monkeypatch.setattr(runtime, "model_factory", lambda _tier="main": model)
    monkeypatch.setattr(get_settings(), "llm_model", "scripted")
    return model
