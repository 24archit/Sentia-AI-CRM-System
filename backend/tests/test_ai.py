import asyncio
import io
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.agents.background import _amount
from app.config import get_settings
from app.db import session_scope
from app.models import Deal, Invoice, Org
from app.services import jobs

from .conftest import new_client

POLICY = "# Returns\n\nShoes can be returned within 10 days with the bill.\n\n# Delivery\n\nDelivery in Pune takes 2 days."


async def upload(c, text=POLICY, name="policy.md", visibility="customer"):
    doc = await c.ok("POST", "/documents/upload", files={"file": (name, text.encode())}, data={"visibility": visibility})
    await jobs.drain()
    return (await c.ok("GET", f"/documents/{doc['id']}"))["document"]


async def chat(c, message, **kw):
    async with c.stream("POST", "/api/chat", json={"message": message, **kw}) as r:
        assert r.status_code == 200, await r.aread()
        return [json.loads(ln[6:]) async for ln in r.aiter_lines() if ln.startswith("data: ")]


async def test_only_changed_parts_are_embedded_again(shop):
    doc = await upload(shop)
    assert doc["status"] == "ready" and doc["stats"]["chunks"] == doc["stats"]["embedded"] == 2
    new = POLICY.replace("10 days", "15 days").encode()
    await shop.ok("PUT", f"/documents/{doc['id']}/file", files={"file": ("policy.md", new)})
    await jobs.drain()
    full = await shop.ok("GET", f"/documents/{doc['id']}")
    assert full["document"]["version"] == 2
    assert {k: full["document"]["stats"][k] for k in ("embedded", "reused", "removed")} == {"embedded": 1, "reused": 1, "removed": 1}
    hits = (await shop.ok("GET", "/search?q=shoes returned days"))["results"]
    assert "15 days" in hits[0]["snippet"] and not any("10 days" in h["snippet"] for h in hits)


async def test_search_isolation_and_delete(shop, other):
    doc = await upload(shop)
    assert (await other.ok("GET", "/search?q=shoes returned"))["results"] == []
    await shop.ok("DELETE", f"/documents/{doc['id']}")
    await jobs.drain()
    assert (await shop.ok("GET", "/search?q=shoes returned"))["results"] == []


async def test_bad_file_is_reported_not_retried(shop):
    doc = await upload(shop, "junk", "x.pdf")
    assert doc["status"] == "failed" and "damaged" in doc["error"]


async def test_website_refresh(shop, monkeypatch):
    from app.services.ingest import pipeline

    page = {"body": b"<main><p>Open 10 to 8</p></main>"}

    async def fake(_url):
        return page["body"], "html"

    monkeypatch.setattr(pipeline, "fetch", fake)
    doc = await shop.ok("POST", "/documents/url", json={"url": "https://example.com/hours", "sync_hours": 6})
    await jobs.drain()
    page["body"] = b"<main><p>Open 11 to 9</p></main>"
    async with session_scope(shop.org["id"]) as db:
        await db.execute(update(pipeline.Document).values(next_sync_at=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()
    async with session_scope(system=True) as db:
        await jobs.enqueue(db, "tick", None)
        await db.commit()
    await jobs.drain()
    full = await shop.ok("GET", f"/documents/{doc['id']}")
    assert "11 to 9" in full["content"] and full["document"]["version"] == 2 and full["document"]["next_sync_at"]


async def test_product_catalogue_keeps_itself_current(shop):
    p = await shop.ok("POST", "/products", json={"name": "Basmati rice", "price_minor": 12000})
    async def run():
        async with session_scope(system=True) as db:
            await db.execute(update(jobs.Job).where(jobs.Job.type == "catalogue", jobs.Job.status == "queued")
                             .values(run_at=datetime.now(UTC)))  # fmt: skip
            await db.commit()
        await jobs.drain()
    await run()
    assert "INR 120.00" in (await shop.ok("GET", "/search?q=basmati rice price"))["results"][0]["snippet"]
    await shop.ok("PUT", f"/products/{p['id']}", json={"name": "Basmati rice", "price_minor": 13500})
    await run()
    assert "INR 135.00" in (await shop.ok("GET", "/search?q=basmati rice price"))["results"][0]["snippet"]


async def test_chat_streams_and_cites(shop, llm):
    await upload(shop)
    llm.turns = [("search_knowledge", {"query": "shoes returned within days"}), "Shoes can be returned in 10 days [1]"]
    events = await chat(shop, "Return time for shoes?")
    kinds = [e["type"] for e in events]
    assert kinds[0] == "start" and kinds[1] == "step" and kinds[-1] == "done"
    assert kinds.count("delta") > 5
    assert "".join(e["text"] for e in events if e["type"] == "delta").strip() == "Shoes can be returned in 10 days [1]"
    assert [c["title"] for c in events[-1]["citations"]] == ["policy"]
    llm.turns = ["Yes"]
    await chat(shop, "Sure?", conversation_id=events[0]["conversation_id"])
    replay = [p.text for c in llm.seen[-1].contents for p in c.parts if p.text]
    assert any("Return time" in t for t in replay) and any("10 days" in t for t in replay)
    ai = (await shop.ok("GET", "/metrics"))["ai"]
    assert ai["runs"] == 2 and ai["tokens_this_month"] == 330 and ai["document_coverage"] == 1


async def test_agent_proposes_and_person_approves_once(shop, llm):
    c = await shop.ok("POST", "/contacts", json={"name": "Ravi", "phone": "9000000009"})
    llm.turns = [("transfer_to_agent", {"agent_name": "sales"}),
                 ("propose_whatsapp", {"contact_id": c["id"], "message": "Namaste Ravi ji", "reason": "Quiet"}),
                 "A message is ready for your approval."]  # fmt: skip
    events = await chat(shop, "Message Ravi")
    assert events[-1]["proposals"][0]["status"] == "pending"
    a = (await shop.ok("GET", "/approvals"))["items"][0]
    assert (await shop.post(f"/api/approvals/{a['id']}/approve", json={"payload_hash": "stale"})).status_code == 422
    body = {"payload_hash": a["payload_hash"], "payload": {**a["payload"], "body": "Namaste Ravi ji, how are you?"}}
    codes = [r.status_code for r in await asyncio.gather(*(shop.post(f"/api/approvals/{a['id']}/approve", json=body) for _ in range(3)))]
    assert codes.count(200) == 1
    done = (await shop.ok("GET", "/approvals?status=decided"))["items"][0]
    assert done["status"] == "done" and done["edited"] and done["result"]["open_url"].startswith("https://wa.me/919000000009?text=Namaste")


async def test_agent_cannot_cross_businesses_or_set_prices(shop, other, llm):
    theirs = await other.ok("POST", "/contacts", json={"name": "Private", "phone": "9000000010"})
    p = await shop.ok("POST", "/products", json={"name": "Fan", "price_minor": 100000})
    mine = await shop.ok("POST", "/contacts", json={"name": "Mine"})
    seen = []

    def capture(req):
        seen.append(str(req.contents[-1]))
        return "ok"

    llm.turns = [("transfer_to_agent", {"agent_name": "sales"}), ("contact_history", {"contact_id": theirs["id"]}),
                 ("propose_whatsapp", {"contact_id": theirs["id"], "message": "hello", "reason": "x"}), capture]  # fmt: skip
    events = await chat(shop, "Show Private")
    assert "does not match any record" in seen[0] and events[-1]["proposals"] == []
    llm.turns = [("transfer_to_agent", {"agent_name": "sales"}), ("propose_quote", {"contact_id": mine["id"],
                 "product_ids": [p["id"]], "quantities": [2], "reason": "asked"}), "Ready"]  # fmt: skip
    await chat(shop, "Quote two fans")
    a = (await shop.ok("GET", "/approvals"))["items"][0]
    r = await shop.ok("POST", f"/approvals/{a['id']}/approve", json={"payload_hash": a["payload_hash"]})
    q = await shop.ok("GET", f"/invoices/{r['result']['invoice_id']}")
    assert q["invoice"]["subtotal_minor"] == 200000


async def test_autonomy_setting(shop, llm):
    llm.turns = [("transfer_to_agent", {"agent_name": "sales"}), ("propose_task", {"title": "Call supplier", "reason": "x"}), "Done"]
    events = await chat(shop, "Remind me")
    assert events[-1]["proposals"][0]["status"] == "done"
    assert (await shop.ok("GET", "/tasks"))["items"][0]["title"] == "Call supplier"
    r = await shop.patch("/api/org", json={"settings": {"autonomy": {"send_message": "auto"}}})
    assert r.status_code == 422


async def test_chat_failures_are_honest(shop, llm):
    llm.turns = [RuntimeError("429 RESOURCE_EXHAUSTED key=secret")]
    events = await chat(shop, "Hi")
    assert events[-1]["type"] == "error" and "secret" not in str(events) and "quota" in events[-1]["message"]
    async with session_scope(system=True) as db:
        (await db.get(Org, shop.org["id"])).monthly_token_limit = 0
        await db.commit()
    assert "allowance" in str(await chat(shop, "Hi"))


async def test_chat_without_model_shows_passages_and_records_gap(shop):
    await upload(shop)
    events = await chat(shop, "shoes returned within days")
    assert "10 days" in events[1]["text"] and "No AI model" in events[1]["text"]
    await chat(shop, "Franchise fees?")
    gaps = (await shop.ok("GET", "/knowledge/gaps"))["items"]
    assert [g["question"] for g in gaps] == ["Franchise fees?"]
    await shop.ok("POST", "/knowledge/answers", json={"question": "Franchise fees?", "answer": "Rs 5 lakh one time."})
    await jobs.drain()
    assert (await shop.ok("GET", "/knowledge/gaps"))["items"] == []
    assert (await shop.ok("GET", "/search?q=franchise fees"))["results"][0]["verified"]
    run = await shop.ok("POST", "/evals/run")
    assert run["hit_at_1"] == 1 and run["cases"] == 1


async def test_ticket_triage_and_reply_draft(shop, llm):
    await upload(shop, "# Salary\n\nShoes returned staff salary secret 99.", "internal.md", "internal")
    await upload(shop)
    llm.turns = [json.dumps({"category": "Return or exchange", "priority": "high", "sentiment": "negative", "language": "Hinglish",
                             "summary": "Wants to return shoes."}), "Aap 10 din mein return kar sakte hain."]  # fmt: skip
    slug = shop.org["slug"]
    t = await new_client().ok("POST", f"/public/{slug}/tickets", json={"name": "Kiran", "phone": "9811111119",
        "subject": "shoes returned", "message": "shoes can be returned within how many days with bill"})  # fmt: skip
    await jobs.drain()
    row = (await shop.ok("GET", "/tickets"))["items"][0]
    assert (row["category"], row["priority"], row["triage"]) == ("Return or exchange", "high", "ai")
    assert "secret 99" not in str(llm.seen[-1].contents)  # internal documents never feed customer replies
    draft = (await shop.ok("GET", f"/tickets/{row['id']}"))["drafts"][0]
    await shop.ok("POST", f"/approvals/{draft['id']}/approve", json={"payload_hash": draft["payload_hash"]})
    seen = await new_client().ok("GET", f"/public/tickets/{t['token']}")
    assert seen["messages"][-1]["body"].startswith("Aap 10 din")


async def test_duplicate_ticket_without_model(shop):
    for _ in range(2):
        await shop.ok("POST", "/tickets", json={"subject": "Fan stopped working", "body": "URGENT the fan stopped after one day"})
        await jobs.drain()
    new, old = (await shop.ok("GET", "/tickets"))["items"]
    assert new["duplicate_of"] == old["id"] and new["triage"] == "rules" and new["priority"] == "high"


async def test_daily_agents_draft_once(shop):
    c = await shop.ok("POST", "/contacts", json={"name": "Ravi", "phone": "9000000011"})
    await shop.ok("POST", "/deals", json={"title": "10 fans", "contact_id": c["id"]})
    inv = await shop.ok("POST", "/invoices", json={"kind": "invoice", "contact_id": c["id"], "lines": [{"name": "Fan", "qty": 1, "rate_minor": 12345600}]})
    await shop.ok("POST", f"/invoices/{inv['id']}/issue")
    async with session_scope(shop.org["id"]) as db:
        old = datetime.now(UTC) - timedelta(days=9)
        await db.execute(update(Deal).values(last_activity_at=old))
        await db.execute(update(Invoice).values(due_date=old.date()))
        await db.commit()
    for _ in range(2):
        await shop.ok("POST", "/agents/run-daily")
        await jobs.drain()
    items = (await shop.ok("GET", "/approvals"))["items"]
    assert sorted(a["agent"] for a in items) == ["collections", "follow_up"]
    assert "₹1,23,456" in next(a for a in items if a["agent"] == "collections")["payload"]["body"]


def test_indian_grouping():
    assert _amount(1234567800, "INR") == "₹1,23,45,678" and _amount(99950, "INR") == "₹999.50"
    assert _amount(123456700, "USD") == "$1,234,567"


async def test_generate_edit_publish_download(shop, llm):
    llm.turns = ["# Return SOP\n\n## Steps\n\n1. Check the bill\n\n| A | B |\n| --- | --- |\n| 1 | **2** |"]
    d = await shop.ok("POST", "/documents/generate", json={"kind": "sop", "title": "Return SOP", "instructions": "simple"})
    await jobs.drain()
    full = await shop.ok("GET", f"/documents/{d['id']}")
    assert full["document"]["status"] == "draft" and "Check the bill" in full["content"]
    await shop.ok("PATCH", f"/documents/{d['id']}", json={"content": full["content"] + "\n\nKeep the zebra receipt."})
    await shop.ok("POST", f"/documents/{d['id']}/publish")
    await jobs.drain()
    assert (await shop.ok("GET", "/search?q=zebra receipt"))["results"][0]["title"] == "Return SOP"
    import docx

    r = await shop.get(f"/api/documents/{d['id']}/download")
    assert docx.Document(io.BytesIO(r.content)).tables[0].cell(1, 1).text == "2"


async def test_fallback_model_takes_over_only_before_output():
    from google.adk.models.llm_request import LlmRequest

    from app.agents.models import WithFallback

    from .conftest import Scripted

    down, up = Scripted(model="a", turns=[RuntimeError("503")]), Scripted(model="b", turns=["hello there"])
    chain = WithFallback(model="a", chain=[down, up])
    out = [r.content.parts[0].text async for r in chain.generate_content_async(LlmRequest(), stream=False)]
    assert out == ["hello there"]
    assert chain.model == "b"  # cost is counted for the model that answered


async def test_reranker_decides_order_and_coverage(shop, monkeypatch):
    from app.services import search, vectors

    for name, text in (("a.md", "Delivery charge in Pune is free"), ("b.md", "Delivery charge policy and delivery notes")):
        await shop.ok("POST", "/documents/upload", files={"file": (name, text.encode())}, data={"visibility": "internal"})
    await jobs.drain()

    async def prefer_free(_query, texts):
        return [2.0 if "free" in t else -11.0 for t in texts]

    monkeypatch.setattr(vectors, "rerank", prefer_free)
    async with session_scope(shop.org["id"]) as db:
        hits = await search.search_documents(db, "delivery charge")
        assert "free" in hits[0].text and hits[0].score > 0 > hits[1].score

    async def nothing(_query, texts):
        return [-11.0] * len(texts)

    monkeypatch.setattr(vectors, "rerank", nothing)
    assert (await shop.ok("GET", "/search?q=delivery"))["weak"] is True


async def test_unsure_scans_go_to_the_vision_model(shop, llm, monkeypatch):
    from PIL import Image

    from app.services.ingest import parsers

    s = get_settings()
    monkeypatch.setattr(s, "ocr_model", "scripted")
    monkeypatch.setattr(s, "ocr_max_model_pages", 1)

    class Unsure:
        def __call__(self, *_a, **_k):
            return type("R", (), {"txts": None, "scores": None, "boxes": None})()

    monkeypatch.setattr(parsers, "_ocr_engine", lambda _lang: Unsure())
    llm.turns = ["चावल 50 रुपये किलो"]
    Image.new("RGB", (200, 80), "white").save(buffer := io.BytesIO(), "PNG")
    doc = await shop.ok("POST", "/documents/upload", files={"file": ("rate.png", buffer.getvalue())},
                        data={"visibility": "internal"})  # fmt: skip
    await jobs.drain()
    found = await shop.ok("GET", f"/documents/{doc['id']}")
    assert "चावल 50" in found["content"] and found["document"]["stats"]["ocr"]
    agents = (await shop.ok("GET", "/metrics"))["ai"]["agents"]
    assert any(a["agent"] == "document_reader" for a in agents)
