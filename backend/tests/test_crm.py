import asyncio
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, func, select, update

from app.db import TenantScopeError, session_scope
from app.models import Contact, Deal, Org
from app.services import jobs

from .conftest import new_client, signup

GSTIN = "27AAPFU0939F1ZV"


async def contact(c, **kw):
    return await c.ok("POST", "/contacts", json={"name": "Ravi", **kw})


async def test_auth_flow(shop):
    c = new_client()
    phone = shop.user["phone"]
    assert (await c.post("/api/auth/login", json={"login": phone, "password": "wrong"})).status_code == 401
    assert (await c.post("/api/auth/login", json={"login": "nobody@x.in", "password": "wrong"})).status_code == 401
    s = await c.ok("POST", "/auth/login", json={"login": phone, "password": "a-long-password"})
    new = await c.ok("POST", "/auth/refresh", json={"refresh_token": s["refresh_token"]})
    assert new["refresh_token"] != s["refresh_token"]
    await c.ok("POST", "/auth/logout", json={"refresh_token": new["refresh_token"]})
    assert (await c.post("/api/auth/refresh", json={"refresh_token": new["refresh_token"]})).status_code == 401
    assert (await c.get("/api/me")).status_code == 401
    r = await c.post("/api/auth/signup", json={"business_name": "Dup", "industry": "retail", "name": "Dup",
                                               "login": phone, "password": "a-long-password"})  # fmt: skip
    assert r.status_code == 409


async def test_login_is_rate_limited(shop):
    c = new_client()
    codes = [(await c.post("/api/auth/login", json={"login": shop.user["phone"], "password": "x"})).status_code
             for _ in range(12)]  # fmt: skip
    assert codes[:10] == [401] * 10 and codes[-1] == 429


async def test_team_roles(shop):
    link = await shop.ok("POST", "/team/invites", json={"name": "Meena", "role": "staff"})
    token = link["url"].rsplit("/", 1)[1]
    c = new_client()
    login = f"meena{shop.org['id']}@x.in"
    s = await c.ok("POST", "/auth/accept-invite", json={"token": token, "login": login, "password": "another-password"})
    assert s["user"]["role"] == "staff" and s["org"]["id"] == shop.org["id"]
    again = await c.post("/api/auth/accept-invite", json={"token": token, "login": "z@x.in", "password": "another-password"})
    assert again.status_code == 400
    c.headers["Authorization"] = f"Bearer {s['access_token']}"
    assert (await c.patch("/api/org", json={"name": "Mine"})).status_code == 403
    assert (await c.get("/api/contacts/export")).status_code == 403
    await shop.ok("PATCH", f"/team/{s['user']['id']}", json={"active": False})
    assert (await c.get("/api/me")).status_code == 401


async def test_one_business_cannot_reach_another(shop, other):
    mine = await contact(shop, phone="9000000001")
    deal = await shop.ok("POST", "/deals", json={"title": "Order", "contact_id": mine["id"]})
    for method, url in (("GET", f"/contacts/{mine['id']}"), ("DELETE", f"/contacts/{mine['id']}"), ("GET", f"/deals/{deal['id']}"),
                        ("DELETE", f"/deals/{deal['id']}")):  # fmt: skip
        assert (await other.request(method, "/api" + url)).status_code == 404
    assert (await other.post("/api/deals", json={"title": "x", "contact_id": mine["id"]})).status_code == 404
    assert (await other.ok("GET", "/contacts"))["items"] == []
    assert await contact(other, phone="9000000001")  # the same customer may exist in both


async def test_scope_covers_every_query_shape(shop, other):
    await contact(shop)
    async with session_scope(other.org["id"]) as db:
        assert await db.scalar(select(func.count(Contact.id))) == 0
        assert await db.scalar(select(func.count()).select_from(Contact)) == 0
        assert await db.scalar(select(func.count()).select_from(select(Contact).subquery())) == 0
        assert (await db.execute(select(Contact.name))).all() == []
        assert (await db.execute(select(Org.name).where(Org.id.in_(select(Contact.org_id))))).all() == []
        assert (await db.execute(update(Contact).values(name="hacked"))).rowcount == 0
        assert (await db.execute(delete(Contact))).rowcount == 0
        assert (await db.execute(select(Org.id, Contact.name).join(Contact, Contact.org_id == Org.id))).all() == []
        db.add(Contact(name="sneaky", org_id=shop.org["id"]))
        with pytest.raises(TenantScopeError):
            await db.flush()
    async with session_scope() as db:
        for stmt in (select(Contact), select(func.count(Deal.id)), select(func.count()).select_from(Contact), delete(Deal)):
            with pytest.raises(TenantScopeError):
                await db.execute(stmt)


async def test_contacts_duplicate_import_export_paging(shop):
    await contact(shop, phone="98765 43210", email="R@X.in")
    assert (await shop.post("/api/contacts", json={"name": "Again", "phone": "+919876543210"})).status_code == 409
    csv = "Customer Name,Mobile No,GST No\nRavi,9876543210,\nसीता,9123456780,\nBad,12,\n=cmd(),9123456781,\n"
    r = await shop.ok("POST", "/contacts/import", files={"file": ("c.csv", csv.encode())})
    assert (r["added"], r["skipped"], r["failed"]) == (2, 1, 1) and r["errors"][0]["row"] == 4
    out = (await shop.get("/api/contacts/export")).text
    assert "सीता" in out and "'=cmd()" in out and ",+919876543210," in out
    first = await shop.ok("GET", "/contacts?limit=2")
    second = await shop.ok("GET", f"/contacts?limit=2&cursor={first['next']}")
    assert len(first["items"]) == 2 and len(second["items"]) == 1 and second["next"] is None
    assert len((await shop.ok("GET", "/contacts?q=%25"))["items"]) == 0  # % is a letter here, not a wildcard


async def test_pipeline(shop):
    c = await contact(shop, phone="9000000002")
    d = await shop.ok("POST", "/deals", json={"title": "20 chairs", "contact_id": c["id"], "value_minor": 500000})
    assert d["stage"] == "Enquiry" and d["score"] > 0 and d["reasons"]
    assert (await shop.patch(f"/api/deals/{d['id']}", json={"stage": "Nope"})).status_code == 422
    moved = await shop.ok("PATCH", f"/deals/{d['id']}", json={"stage": "Packed"})
    assert moved["score"] > d["score"]
    await shop.ok("PATCH", f"/deals/{d['id']}", json={"status": "won"})
    full = await shop.ok("GET", f"/deals/{d['id']}")
    assert [a["title"] for a in full["activities"]] == ["Marked won", "Moved from Enquiry to Packed"]
    m = (await shop.ok("GET", "/metrics"))["business"]
    assert m["won"] == 1 and m["win_rate"] == 1 and m["won_value"] == 500000


async def make_invoice(c, buyer, **kw):
    return await c.ok("POST", "/invoices", json={"kind": "invoice", "contact_id": buyer["id"], "lines": [
        {"name": "Chair", "qty": 2, "rate_minor": 100000, "gst_rate": 18}], **kw})  # fmt: skip


async def test_gst_invoice_life(shop):
    org = await shop.ok("PATCH", "/org", json={"gstin": GSTIN, "upi_id": "shop@okaxis"})
    assert org["state_code"] == "27"
    buyer = await contact(shop, phone="9000000003", state_code="29")
    inv = await make_invoice(shop, buyer)
    assert inv["number"] is None and inv["igst_minor"] == 36000 and inv["cgst_minor"] == 0
    assert (await shop.get(f"/api/public/invoices/{inv['share_token']}")).status_code == 404
    inv = await shop.ok("POST", f"/invoices/{inv['id']}/issue")
    assert inv["number"].endswith("/00001") and inv["total_minor"] == 236000
    assert (await shop.post(f"/api/invoices/{inv['id']}/issue")).status_code == 422
    body = {"kind": "invoice", "contact_id": buyer["id"], "lines": inv["lines"][:0] or [{"name": "x", "qty": 1, "rate_minor": 1}]}
    assert (await shop.put(f"/api/invoices/{inv['id']}", json=body)).status_code == 409
    public = await new_client().ok("GET", f"/public/invoices/{inv['share_token']}")
    assert "am=2360.00" in public["upi"]["link"] and public["upi"]["qr"].startswith("<svg")
    pay = {"method": "upi", "paid_on": date.today().isoformat()}
    r = await shop.ok("POST", f"/invoices/{inv['id']}/payments", json={**pay, "amount_minor": 200000})
    assert r["status"] == "issued"
    assert (await shop.post(f"/api/invoices/{inv['id']}/payments", json={**pay, "amount_minor": 36001})).status_code == 422
    r = await shop.ok("POST", f"/invoices/{inv['id']}/payments", json={**pay, "amount_minor": 36000})
    assert r["status"] == "paid"
    assert (await shop.delete(f"/api/contacts/{buyer['id']}")).status_code == 409


async def test_numbers_have_no_gaps_or_repeats_under_load(shop):
    buyer = await contact(shop)
    drafts = [await make_invoice(shop, buyer) for _ in range(8)]
    done = await asyncio.gather(*(shop.post(f"/api/invoices/{d['id']}/issue") for d in drafts + drafts[:3]))
    numbers = sorted(r.json()["number"] for r in done if r.status_code == 200)
    assert [int(n[-5:]) for n in numbers] == list(range(1, 9))


async def test_simultaneous_payments_cannot_overpay(shop):
    inv = await make_invoice(shop, await contact(shop))
    await shop.ok("POST", f"/invoices/{inv['id']}/issue")
    pay = {"method": "cash", "paid_on": date.today().isoformat(), "amount_minor": 150000}
    codes = [r.status_code for r in await asyncio.gather(
        *(shop.post(f"/api/invoices/{inv['id']}/payments", json=pay) for _ in range(4)))]  # fmt: skip
    assert codes.count(200) == 1


async def test_quote_accept_and_convert(shop):
    buyer = await contact(shop)
    q = await make_invoice(shop, buyer, kind="quote")
    q = await shop.ok("POST", f"/invoices/{q['id']}/issue")
    pub = new_client()
    await pub.ok("POST", f"/public/invoices/{q['share_token']}/accept")
    assert (await pub.post(f"/api/public/invoices/{q['share_token']}/accept")).status_code == 409
    inv = await shop.ok("POST", f"/invoices/{q['id']}/convert")
    assert inv["kind"] == "invoice" and inv["status"] == "draft" and inv["total_minor"] == q["total_minor"]
    assert (await shop.post(f"/api/invoices/{q['id']}/convert")).status_code == 409


async def test_public_forms(shop):
    pub, slug = new_client(), shop.org["slug"]
    await pub.ok("POST", f"/public/{slug}/leads", json={"name": "Kiran", "phone": "9811111111", "message": "Need 5 fans", "consent": True})
    await pub.ok("POST", f"/public/{slug}/leads", json={"name": "Bot", "phone": "9811111112", "website": "http://spam"})
    deals = (await shop.ok("GET", "/deals"))["items"]
    assert [d["title"] for d in deals] == ["Need 5 fans"]
    assert (await shop.ok("GET", "/contacts"))["items"][0]["consent_at"]
    t = await pub.ok("POST", f"/public/{slug}/tickets", json={"name": "Imposter", "phone": "9811111111", "subject": "Broken", "message": "Fan broke"})
    assert (await shop.ok("GET", "/contacts"))["items"][0]["name"] == "Kiran"  # forms cannot rename people
    ticket = (await shop.ok("GET", "/tickets"))["items"][0]
    await shop.ok("POST", f"/tickets/{ticket['id']}/messages", json={"body": "secret note", "internal": True})
    await shop.ok("POST", f"/tickets/{ticket['id']}/messages", json={"body": "We will help"})
    seen = await pub.ok("GET", f"/public/tickets/{t['token']}")
    assert [m["body"] for m in seen["messages"]] == ["Fan broke", "We will help"] and seen["status"] == "pending"
    await pub.ok("POST", f"/public/tickets/{t['token']}/messages", json={"body": "Thanks"})
    assert (await shop.ok("GET", f"/tickets/{ticket['id']}"))["ticket"]["status"] == "open"
    key = (await shop.ok("POST", "/org/hook-key"))["key"]
    await pub.ok("POST", "/public/hooks/leads", headers={"X-API-Key": key}, json={"name": "Ad lead", "phone": "9811111113", "source": "ads"})
    assert (await pub.post("/api/public/hooks/leads", headers={"X-API-Key": "no"}, json={"name": "No", "phone": "9811111113"})).status_code == 401


async def test_tasks_and_products(shop):
    past = (date.today() - timedelta(days=2)).isoformat() + "T10:00:00Z"
    t = await shop.ok("POST", "/activities", json={"kind": "task", "title": "Call Ravi", "due_at": past})
    assert len((await shop.ok("GET", "/tasks"))["items"]) == 1
    await shop.ok("PATCH", f"/activities/{t['id']}", json={"done": True})
    assert (await shop.ok("GET", "/tasks"))["items"] == []
    p = {"name": "Fan", "sku": "F1", "price_minor": 150000}
    await shop.ok("POST", "/products", json=p)
    assert (await shop.post("/api/products", json=p)).status_code == 409


async def test_jobs_retry_then_stop(monkeypatch):
    calls = []

    async def flaky(_org, payload):
        calls.append(payload["n"])
        raise ValueError("boom")

    monkeypatch.setitem(jobs.HANDLERS, "flaky", flaky)
    async with session_scope(system=True) as db:
        await jobs.enqueue(db, "flaky", None, {"n": 1}, max_attempts=2, dedupe="one")
        await jobs.enqueue(db, "flaky", None, {"n": 2}, max_attempts=2, dedupe="one")
        await db.commit()
    await jobs.drain()
    assert calls == [1]  # deduplicated, and the retry waits
    async with session_scope(system=True) as db:
        job = await db.scalar(select(jobs.Job).where(jobs.Job.type == "flaky"))
        assert job.status == "queued" and job.last_error == "boom"
        job.run_at = job.created_at
        await db.commit()
    await jobs.drain()
    async with session_scope(system=True) as db:
        assert (await db.scalar(select(jobs.Job).where(jobs.Job.type == "flaky"))).status == "failed"


async def test_each_job_runs_once_with_many_workers(monkeypatch):
    done = []

    async def count(_org, payload):
        done.append(payload["n"])

    monkeypatch.setitem(jobs.HANDLERS, "count", count)
    async with session_scope(system=True) as db:
        for n in range(30):
            await jobs.enqueue(db, "count", None, {"n": n})
        await db.commit()
    await asyncio.gather(*(jobs.drain() for _ in range(6)))
    assert sorted(done) == list(range(30))


async def test_foreign_business_has_no_indian_tax_split():
    c = await signup(country="AE", currency="AED", login=f"o{id(object())}@dubai.ae")
    inv = await make_invoice(c, await contact(c, phone="501234567"))
    assert inv["currency"] == "AED" and inv["cgst_minor"] == 0 and inv["igst_minor"] == 36000


async def test_forgotten_password(shop, other):
    url = (await shop.ok("POST", "/team/invites", json={"name": "Vik", "role": "staff"}))["url"]
    c = new_client()
    joined = await c.ok("POST", "/auth/accept-invite", json={
        "token": url.rsplit("/", 1)[1], "login": f"vik@{shop.org['slug']}.example.com", "password": "first-password"})  # fmt: skip
    vik = joined["user"]["id"]
    assert (await other.request("POST", f"/api/team/{vik}/reset-link")).status_code == 404
    c.headers["Authorization"] = f"Bearer {joined['access_token']}"
    assert (await c.request("POST", f"/api/team/{shop.user['id']}/reset-link")).status_code == 403
    assert (await shop.request("POST", f"/api/team/{shop.user['id']}/reset-link")).status_code == 403

    token = (await shop.ok("POST", f"/team/{vik}/reset-link"))["url"].rsplit("/", 1)[1]
    steal = {"token": token, "login": "thief@example.com", "password": "thief-password"}
    assert (await c.request("POST", "/api/auth/accept-invite", json=steal)).status_code == 400
    body = {"token": token, "password": "second-password"}
    assert (await c.ok("POST", "/auth/reset", json=body))["user"]["id"] == vik
    assert (await c.request("POST", "/api/auth/reset", json=body)).status_code == 400
    old = await c.request("POST", "/api/auth/refresh", json={"refresh_token": joined["refresh_token"]})
    assert old.status_code == 401
    kept = await shop.ok("POST", "/auth/password", json={"current": "a-long-password", "new": "another-password"})
    await shop.ok("POST", "/auth/refresh", json={"refresh_token": kept["refresh_token"]})
