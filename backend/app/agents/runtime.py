"""Runs any ADK agent, streams what it does, and records what it cost.

Conversation history lives in our own database and is replayed into a throwaway
ADK session per request, so any API replica can answer any message.
"""

import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from google.adk.agents import LlmAgent, RunConfig
from google.adk.agents.run_config import StreamingMode
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel
from sqlalchemy import func, select, update

from ..config import get_settings
from ..db import now, session_scope
from ..models import AgentRun, Org
from . import models

log = logging.getLogger("sentia.agents")
APP = "sentia"


class AiUnavailable(Exception):
    """Shown to the person as is."""


def _default_model(tier: str = "main") -> BaseLlm:
    if not get_settings().ai_enabled:
        raise AiUnavailable("No AI model is configured")
    return models.build(tier)


# Tests replace this with a scripted model.
model_factory: Callable[..., BaseLlm] = _default_model


@dataclass
class RunLog:
    id: str
    text: str = ""
    steps: list[dict] = field(default_factory=list)
    status: str = "running"
    error: str | None = None


async def tokens_this_month(db) -> int:
    start = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return await db.scalar(
        select(func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0))
        .where(AgentRun.created_at >= start)
    )  # fmt: skip


async def start_run(org_id: str, agent: str, trigger: str, ref: str | None = None,
                    model: str | None = None) -> RunLog:  # fmt: skip
    async with session_scope(org_id) as db:
        org = await db.get(Org, org_id)
        if await tokens_this_month(db) >= org.monthly_token_limit:
            raise AiUnavailable("This month's AI allowance is used up. An admin can raise it.")
        run = AgentRun(agent=agent, trigger=trigger, ref=ref, model=model)
        db.add(run)
        await db.commit()
        return RunLog(run.id)


def _friendly(exc: Exception) -> str:
    text = f"{type(exc).__name__} {exc}".lower()
    if "limitexceeded" in text and "llm" in text:
        return "The assistant took too many steps. Try a more specific question."
    if "429" in text or "resource_exhausted" in text or "ratelimit" in text:
        return "The AI provider is busy or out of quota. Please try again in a minute."
    if "401" in text or "403" in text or "api key" in text or "authentication" in text:
        return "The AI provider rejected our key. Please ask an admin to check it."
    if "timeout" in text:
        return "The AI provider took too long to answer. Please try again."
    return "The assistant could not finish this answer. Please try again."


async def stream(
    org_id: str, run: RunLog, agent: LlmAgent, message: str | list[types.Part], history: list[tuple[str, str]] = (),
) -> AsyncIterator[dict]:  # fmt: skip
    """Yield {"type": "delta" | "step"} and always close the run record."""
    s = get_settings()
    message = [types.Part(text=message)] if isinstance(message, str) else message
    sessions = InMemorySessionService()
    session = await sessions.create_session(app_name=APP, user_id=org_id)
    for role, content in history:
        await sessions.append_event(session, Event(
            author="user" if role == "user" else agent.name, invocation_id="history",
            content=types.Content(role="user" if role == "user" else "model",
                                  parts=[types.Part(text=content)]),
        ))  # fmt: skip
    runner = Runner(app_name=APP, agent=agent, session_service=sessions)
    config = RunConfig(streaming_mode=StreamingMode.SSE, max_llm_calls=s.llm_max_calls_per_turn)
    started, first, tokens_in, tokens_out, cost, streamed = time.monotonic(), None, 0, 0, 0.0, ""
    try:
        async for event in runner.run_async(
            user_id=org_id, session_id=session.id, run_config=config,
            new_message=types.Content(role="user", parts=message),
        ):  # fmt: skip
            if event.error_code and not event.content:
                raise RuntimeError(f"{event.error_code}: {event.error_message}")
            if event.usage_metadata and not event.partial:
                used_in = event.usage_metadata.prompt_token_count or 0
                used_out = (event.usage_metadata.candidates_token_count or 0) + (
                    event.usage_metadata.thoughts_token_count or 0)  # fmt: skip
                price_in, price_out = s.price(agent.model.model)
                cost += (used_in * price_in + used_out * price_out) / 1e6
                tokens_in, tokens_out = tokens_in + used_in, tokens_out + used_out
            parts = event.content.parts if event.content and event.content.parts else []
            for part in parts:
                if part.function_call and not event.partial:
                    step = {"tool": part.function_call.name, "agent": event.author}
                    run.steps.append(step)
                    yield {"type": "step", **step}
            text = "".join(p.text for p in parts if p.text and not p.thought)
            if event.partial:
                streamed += text
            else:  # the closing event repeats what was streamed; send only what is new
                text = text[len(streamed) :] if text.startswith(streamed) else ("" if streamed else text)
                streamed = ""
            if text:
                first = first or time.monotonic()
                run.text += text
                yield {"type": "delta", "text": text}
        run.status = "ok"
    except (GeneratorExit, BaseException) as exc:
        if isinstance(exc, Exception):
            run.status, run.error = "failed", _friendly(exc)
            log.warning("agent run %s failed", run.id, exc_info=exc)
        else:
            run.status = "stopped"
            raise
    finally:
        await _close(org_id, run, {
            "status": run.status, "model": agent.model.model, "error": run.error, "steps": run.steps,
            "input_tokens": tokens_in, "output_tokens": tokens_out, "cost_usd": cost,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "first_token_ms": int((first - started) * 1000) if first else None,
        })  # fmt: skip


async def _close(org_id: str, run: RunLog, values: dict):
    import asyncio

    async def save():
        async with session_scope(org_id) as db:
            await db.execute(update(AgentRun).where(AgentRun.id == run.id).values(**values))
            await db.commit()

    await asyncio.shield(asyncio.ensure_future(save()))


async def ask(org_id: str, *, agent: str, trigger: str, instruction: str,
              message: str | list[types.Part],
              schema: type[BaseModel] | None = None, ref: str | None = None, tier: str = "main"):  # fmt: skip
    """One-shot call with no tools. Returns (parsed schema or text, run id)."""
    model = model_factory(tier)
    run = await start_run(org_id, agent, trigger, ref)
    llm = LlmAgent(name=agent, model=model, instruction=lambda _: instruction, output_schema=schema,
                   disallow_transfer_to_parent=True, disallow_transfer_to_peers=True)  # fmt: skip
    async for _ in stream(org_id, run, llm, message):
        pass
    if run.status != "ok":
        raise AiUnavailable(run.error or "The assistant stopped")
    text = run.text.strip()
    if schema is None:
        return text, run.id
    start, end = text.find("{"), text.rfind("}")
    try:
        return schema.model_validate(json.loads(text[start : end + 1])), run.id
    except ValueError as exc:
        raise AiUnavailable("The AI model returned an unusable answer") from exc
