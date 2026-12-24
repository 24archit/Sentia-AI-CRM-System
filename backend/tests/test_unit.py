import io
from datetime import date

import pytest

from app.config import Settings
from app.db import new_id
from app.services import gst
from app.services.ingest.chunker import TARGET, chunk
from app.services.ingest.fetch import fetch
from app.services.ingest.parsers import Block, parse, parse_markdown
from app.services.jobs import PermanentError
from app.services.records import RuleError, normalize_phone
from app.services.vectors import tokenize


def test_ids_sort_by_time_and_are_uuid7():
    ids = [new_id() for _ in range(500)]
    assert len(set(ids)) == 500 and all(len(i) == 32 and i[12] == "7" and i[16] in "89ab" for i in ids)


def test_gstin():
    assert gst.validate_gstin("27aapfu0939f1zv") == "27AAPFU0939F1ZV"
    for bad in ("27AAPFU0939F1ZX", "99AAPFU0939F1ZV", "hello"):
        with pytest.raises(ValueError):
            gst.validate_gstin(bad)


def test_tax_split():
    line = {"qty": 3, "rate_minor": 9999, "gst_rate": 18, "discount_pct": 10}
    local = gst.compute([line], taxed=True, interstate=False)
    assert local["subtotal_minor"] == 26997
    assert local["cgst_minor"] == local["sgst_minor"] == 2430 and local["igst_minor"] == 0
    away = gst.compute([line], taxed=True, interstate=True)
    assert away["igst_minor"] == 4859 and away["cgst_minor"] == 0
    assert gst.compute([line], taxed=False, interstate=False)["total_minor"] == 26997


def test_financial_year_and_number_length():
    assert gst.financial_year(date(2027, 3, 31)) == "2627" and gst.financial_year(date(2027, 4, 1)) == "2728"
    assert len(gst.document_number("invoice", date(2026, 12, 1), 99999)) <= 16


def test_phone():
    assert normalize_phone("098765 43210") == normalize_phone("+91-98765-43210") == "+919876543210"
    assert normalize_phone("  ") is None
    with pytest.raises(RuleError):
        normalize_phone("12")


def test_indic_words_stay_whole():
    assert tokenize("वापसी की नीति, தமிழ்") == ["वापसी", "की", "नीति", "தமிழ்"]


def test_big_table_repeats_header_and_loses_no_rows():
    rows = [["Item", "Price"]] + [[f"Item number {i}", str(i)] for i in range(300)]
    from app.services.ingest.parsers import markdown_table

    pieces = chunk([Block("heading", "Rates", 1), Block("table", markdown_table(rows))], "Price list")
    assert len(pieces) > 3
    assert all(p.text.startswith("| Item | Price |\n|") and len(p.text) <= TARGET + 60 for p in pieces)
    assert sum(p.text.count("Item number") for p in pieces) == 300
    assert pieces[0].heading == "Price list > Rates"


def test_long_text_splits_and_respects_headings():
    text = "# A\n\n" + "यह एक वाक्य है। " * 300 + "\n\n# B\n\nshort"
    pieces = chunk(parse_markdown(text), "Doc")
    assert all(len(p.text) <= TARGET for p in pieces)
    assert pieces[-1].heading.endswith("B") and pieces[-1].text == "short"


def test_office_formats():
    import docx
    import openpyxl
    from pptx import Presentation

    d = docx.Document()
    d.add_heading("Return policy", 1)
    d.add_paragraph("Returns within 7 days.")
    t = d.add_table(2, 2)
    for i, v in enumerate(["Category", "Days", "Shoes", "10"]):
        t.cell(i // 2, i % 2).text = v
    buf = io.BytesIO()
    d.save(buf)
    kinds = [(b.kind, b.text.split("\n")[0]) for b in parse("a.docx", buf.getvalue())]
    assert kinds == [("heading", "Return policy"), ("text", "Returns within 7 days."), ("table", "| Category | Days |")]

    w = openpyxl.Workbook()
    w.active.append(["Rice", 55])
    buf = io.BytesIO()
    w.save(buf)
    assert "| Rice | 55 |" in parse("a.xlsx", buf.getvalue())[1].text

    p = Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text, s.placeholders[1].text = "Plan", "Open two shops"
    buf = io.BytesIO()
    p.save(buf)
    assert [b.text for b in parse("a.pptx", buf.getvalue())] == ["Plan", "Open two shops"]


def test_other_formats():
    assert parse("a.csv", "नाम;भाव\nचावल;55".encode())[0].text.endswith("| चावल | 55 |")
    html = b"<nav>Menu</nav><main><h2>Hours</h2><p>10 to 8</p><table><tr><th>D</th></tr><tr><td>Mon</td></tr></table></main>"
    blocks = parse("a.html", html)
    assert [b.kind for b in blocks] == ["heading", "text", "table"] and "Menu" not in str(blocks)
    mail = b"Subject: Order\r\nFrom: a@b.in\r\nContent-Type: text/plain\r\n\r\nPlease send 5 bags"
    assert parse("a.eml", mail)[-1].text == "Please send 5 bags"
    for name, data in (("a.exe", b"x"), ("a.docx", b"not a zip"), ("a.pdf", b"nope"), ("a.png", b"nope")):
        with pytest.raises(PermanentError):
            parse(name, data)


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/latest/meta-data",
    "http://[::1]/", "http://10.0.0.5/", "file:///etc/passwd", "http://u:p@example.com/", "http://example.com:6379/",
    "http://[::ffff:127.0.0.1]/", "http://0x7f000001/"])  # fmt: skip
async def test_private_addresses_are_refused(url):
    with pytest.raises((PermanentError, ValueError)):
        await fetch(url)


def test_production_refuses_unsafe_settings():
    good = {"env": "production", "jwt_secret": "x" * 40, "database_url": "postgresql+asyncpg://a/b",
            "qdrant_url": "http://q", "embedder": "e5", "_env_file": None}  # fmt: skip
    Settings(**good)
    for bad in ({"jwt_secret": "short"}, {"database_url": "sqlite+aiosqlite:///x"}, {"qdrant_url": ""}, {"embedder": "hash"}):
        with pytest.raises(ValueError):
            Settings(**{**good, **bad})


def test_one_key_selects_open_models_with_a_price_cap(monkeypatch):
    from app.agents import models

    s = Settings(_env_file=None, openrouter_api_key="k", llm_model="", ocr_model="")
    assert s.ai_enabled and "deepseek" in s.llm_model and "qwen" in s.ocr_model
    monkeypatch.setattr(models, "get_settings", lambda: s)
    provider = models._openrouter(s.llm_model, "main")["extra_body"]["provider"]
    assert provider["data_collection"] == "deny" and provider["max_price"]["prompt"] == s.price(s.llm_model)[0]
    chosen = Settings(_env_file=None, openrouter_api_key="k", llm_model="ollama_chat/x", ocr_model="")
    assert chosen.llm_fallback_model == "" and chosen.price("ollama_chat/x") == (0.0, 0.0)


async def test_free_google_key_runs_every_job_on_gemma(monkeypatch):
    from google.adk.models.google_llm import Gemini
    from google.adk.models.llm_request import LlmRequest
    from google.adk.models.llm_response import LlmResponse

    from app.agents import models

    s = Settings(_env_file=None, google_api_key="k", llm_model="", llm_fast_model="", llm_fallback_model="", ocr_model="")
    assert s.ai_enabled and s.price(s.llm_model) == (0.0, 0.0)
    assert all(m.startswith("gemma-4") for m in (s.llm_model, s.llm_fast_model, s.llm_fallback_model, s.ocr_model))
    monkeypatch.setattr(models, "get_settings", lambda: s)
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    sent = []

    async def record(self, request, stream=False):
        sent.append((request.model, request.config))
        if self.model == s.llm_model:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        yield LlmResponse(turn_complete=True)

    monkeypatch.setattr(Gemini, "generate_content_async", record)
    request = LlmRequest()
    assert [r async for r in models.build("main").generate_content_async(request)]
    assert [name for name, _ in sent] == [s.llm_model, s.llm_fallback_model]
    config = sent[0][1]
    assert config.max_output_tokens == s.llm_max_output_tokens and config.thinking_config.thinking_level == "HIGH"
    assert request.config.thinking_config is None  # the caller's request is left alone
