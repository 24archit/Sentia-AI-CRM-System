# Sentia CRM

A CRM for small businesses, in India first. Customers, deals, GST quotes and invoices, support tickets and a
knowledge base in one app, with AI agents that prepare work and wait for a person to approve it. It works on
phones, on computers and as an Android app, and it can run entirely on open-source models.

## What it does

| Area | Included |
| --- | --- |
| Sales | Contacts with CSV import and export, a deal board, stages and extra fields for 22 trades, explained lead scores, tasks, history |
| Billing | Quotes and invoices with CGST, SGST and IGST, GSTIN check, financial-year numbering, part payments, UPI QR code, WhatsApp sharing |
| Support | Tickets, reply deadlines, duplicate detection, private notes, a tracking page for customers |
| Documents | PDF, Word, Excel, PowerPoint, CSV, email, web pages, scans and photos. Tables stay tables. Scans are read with OCR |
| Automatic updates | Web pages are checked again on a schedule, the price list follows your products, and only changed passages are processed again |
| Assistant | Streaming chat in English, Hindi, Hinglish and other languages, with links to the source document |
| Agents | Sales, support, document writing and analysis in chat. Ticket triage, reply drafts, follow-ups and payment reminders in the background |
| Measuring and correcting | Approval rate, answer ratings, document coverage, speed and cost for each agent, unanswered questions, verified answers, accuracy tests |

Agents never contact a customer on their own. Messages, replies, quotes and documents wait for approval.

## Start it

You need Docker.

```bash
cp .env.example .env    # fill in the three secrets, and an AI key if you have one
docker compose up -d --build
```

Open http://localhost:8080 and create your business. The first document takes a few minutes, because about 700 MB of
search models are downloaded once.

For a real server, point a domain at it and set `SITE_ADDRESS`, `HTTP_PORT`, `HTTPS_PORT` and `APP_URL` as shown in
`.env.example`. The HTTPS certificate is automatic. Back up the `pg` volume: it holds everything, including uploaded
files. The search index can be rebuilt from it.

## AI models and cost

The CRM works without a model, using rules and templates. To add one, choose:

1. **Hosted open-weight models.** Set `OPENROUTER_API_KEY`. DeepSeek V4.1 Flash answers, Qwen 4 35B does quick jobs and
   difficult scans, and GLM 5.3 Flash takes over if the first is down.
2. **Free, for demos.** Set `GOOGLE_API_KEY` to run Gemma 4, an open model, at no charge within daily limits. Google may
   use what is sent to improve its products, so keep real customer data out.
3. **Your own GPU.** Set `LLM_MODEL=ollama_chat/...` or `hosted_vllm/...`. There is no cost per message.
4. **Any other provider** that Gemini or LiteLLM supports.

How cost is kept down:

- Search, reranking and OCR run on your own server for free.
- Plain database queries decide which deals and invoices need attention. A model only writes the words.
- Short jobs use the cheaper model, and answers have a length limit.
- Each request sets a maximum price per token and is only sent to hosts that do not train on your data.
- Each business has a monthly token limit. Agents stop when it is reached.

### Check a model before you trust it

```bash
cd backend
python -m evals.scenarios    # real situations through the real agents, with the model in .env
python -m evals.retrieval    # does search find the right passage?
```

Search results on 58 questions (43 with an answer in the documents, 15 without), in English, Hindi, Hinglish and
other languages:

| Setup | Right passage first | In top five |
| --- | --- | --- |
| multilingual-e5-small, meaning only | 63% | 81% |
| Plus word matching | 65% | 86% |
| BGE-M3 plus word matching | 72% | 93% |
| **multilingual-e5-small, word matching and bge-reranker-v2-m3 (used here)** | **79%** | **100%** |

This is a small test on one set of documents, and the "not covered" threshold was chosen on the same questions. Add
your own under Documents, Accuracy tests.

The reranker took 1.7 seconds per search on a laptop CPU and 0.2 seconds on its RTX 3050. To use an NVIDIA GPU, install
`requirements-gpu.txt` in place of `onnxruntime` and set `GPU=true`. The Docker image is CPU only. On a very small server, set `RERANKER=false`.

## How it is built

```text
client/   React and TypeScript, also packaged for Android with Capacitor
backend/  FastAPI, with agents built on Google ADK
  app/api       web endpoints
  app/agents    the assistant, its tools, background agents, model selection
  app/services  billing rules, search, document reading, jobs, approvals, metrics
  evals         accuracy and behaviour checks
PostgreSQL holds all data and the job queue. Qdrant holds the search index.
```

- **Businesses are kept apart** in the database session itself. A query without a business fails instead of returning
  everyone's data.
- **To grow**, run more copies: `docker compose up -d --scale api=3 --scale worker=4`. The API keeps no state, and
  workers share the queue safely.

## Free demo hosting

Every push to `main` publishes `backend/` to a Hugging Face Space (`.github/workflows/sync_hf.yml`) and `client/` to Vercel.
The data lives in Supabase (PostgreSQL) and Qdrant Cloud.

- Set these in the Space: `ENV=production`, `MIGRATE_ON_START=true`, `JWT_SECRET`, `DATABASE_URL` (Supabase session pooler,
  port 5432), `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=4`, `QDRANT_URL`, `QDRANT_API_KEY`, `APP_URL`, `ALLOWED_ORIGINS`, `TRUST_PROXY=true`, and
  `GOOGLE_API_KEY` for free AI agents (Gemma 4; for made-up data only, see `.env.example`) or `OPENROUTER_API_KEY`.
- The Space's address is set in `client/vercel.json`.
- Free plans sleep when unused, so the first visit can be slow. Use a paid server for real customers.

## Develop

```bash
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt -c constraints.txt   # Windows: .venv\Scripts\pip
alembic upgrade head
uvicorn app.main:app --reload     # uses SQLite and a local index; no services needed

cd client
npm install && npm run dev        # http://localhost:5173
```

Tests: `pytest` and `ruff check .` in `backend`, `npm run lint` and `npm run build` in `client`. Set
`TEST_DATABASE_URL` and `TEST_QDRANT_URL` to run the tests on PostgreSQL and Qdrant.

## Android app

You need Android Studio with JDK 21. The app must know your server's address:

```bash
cd client
VITE_API_BASE=https://crm.yourshop.in VITE_PUBLIC_URL=https://crm.yourshop.in npm run build
npx cap sync android
npx cap open android
```

Before publishing, choose your own `appId` in `capacitor.config.ts` and replace the default icon. For iPhone, run
`npx cap add ios` on a Mac.

## Not included yet

- WhatsApp messages open in your own WhatsApp, ready to send. Automatic sending needs Meta's Business API.
- No email or SMS sending. For a forgotten password, an admin makes a one-time link under Settings, Team. For the
  owner, run `docker compose exec api python -m app.reset_password THEIR_PHONE_OR_EMAIL` on the server.
- E-invoicing (IRN), e-way bills and GST return filing.
- The screens are in English. The assistant and documents work in many languages.
