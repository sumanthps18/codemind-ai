# CodeMind AI

Explore a GitHub branch or ZIP snapshot, trace imports, investigate a stack trace and ask questions with links back to matching lines. The app never runs uploaded code.

## Run locally

Install Python 3.13, Node.js 22 and Git. These PowerShell commands use separate terminals from the repository root. On macOS or Linux use .venv/bin/python in place of .venv/Scripts/python.exe and npm in place of npm.cmd.

For a quick development run, leave the environment files absent. This uses a local SQLite database, hashed features and source excerpts. No model download or external account is required. Without a persistent JWT secret, sessions expire on API restart.

```powershell
Set-Location backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000 --no-access-log
```

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Visit [localhost:5173](http://localhost:5173) and create an account. The [Swagger UI](http://localhost:8000/docs) lists all API endpoints. The [health check](http://localhost:8000/health) tests database connectivity and schema availability.

Choose **Connect repository**. Preview a public HTTPS GitHub URL and select a branch, or choose **Upload ZIP**. Wait for the status to reach Ready. Try asking which file defines a particular function. Select a citation to inspect the source. Architecture and Change impact show static relationships. Bug investigation accepts a pasted error, description or a text log.

## PostgreSQL and model setup

1. Use a new PostgreSQL database with pgvector available. For local Docker Compose, set POSTGRES_PASSWORD to a random password in the root .env, then run `docker compose up -d db`. Compose binds the database to localhost. For Supabase, use the direct connection or session pooler from Connect and add SSL. Use a database owner connection restricted to the backend. Never put a connection string in Vite.
2. Copy backend/.env.example to backend/.env. Set DATABASE_URL with the matching URL-encoded password. Generate a private random JWT_SECRET with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Keep it stable across processes. Do not use the placeholder password.
3. From backend/ run the following commands. Migrations create the vector extension, application tables, row-level security and indexes. The API accesses data as the database owner and checks ownership on every repository request. There are no public Data API policies.

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-ai.txt
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000 --no-access-log
```

The example selects Sentence Transformers with 384-dimensional vectors. The first request downloads model weights. Set RERANKER_MODEL to cross-encoder/ms-marco-MiniLM-L-6-v2 for neural reranking. Reindex after changing models. A dimension change also needs a migration. Configure LLM_PROVIDER=openai, LLM_MODEL and LLM_API_KEY for generated answers. A compatible chat-completions server can be selected with LLM_BASE_URL. Missing or unverifiable responses fall back to labeled evidence. [Retrieval details and evaluation instructions](docs/RAG.md) describe the ranking, citations and limitations.

## Authentication and privacy

- Register a GitHub OAuth app with homepage FRONTEND_ORIGIN and callback `{API_ORIGIN}/api/github/callback`. Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET on the API. Use Settings to link the account. The GitHub OAuth repo scope includes write permissions. The importer only requests repository data. Review that scope before granting it. Disconnecting clears the stored encrypted token. Revoke the app at GitHub to withdraw the upstream grant.
- Password recovery needs SMTP_HOST, SMTP_PORT, MAIL_FROM and optionally SMTP_USER and SMTP_PASSWORD. The SMTP server must support STARTTLS. Password reset links expire in 20 minutes. Logout revokes the user's sessions on every device.
- Import only code you are allowed to store and share. Remove credentials first. Uploaded ZIP bytes, **including excluded files**, remain in PostgreSQL for reindexing. GitHub archives are processed in memory. Disconnecting GitHub or losing upstream access does not purge previously imported code. Delete the repository in CodeMind to remove the snapshot, messages, investigations and related data. Account for backup retention separately.
- External generation transmits selected code excerpts and question text to the configured provider. Redaction is best effort. Choose evidence-only in Settings to avoid remote generation. Do not upload sensitive logs.
- The default limits are 20 MiB compressed, 80 MiB expanded, 3,000 eligible files, 500,000 bytes per file and 20,000 chunks. Only UTF-8 text in supported formats is indexed. Only stored and deflated, unencrypted ZIP entries are supported. Custom glob patterns supplement built-in exclusions. Branch selection lists the default plus up to 100 branches.
- Python, JavaScript, JSX, TypeScript and TSX have syntax-aware parsing. Other supported text uses bounded fallback chunks. Static call names, routes, models and test links can be incomplete. Investigations do not run fixes. Reindex checks GitHub for changes. Upload a new ZIP for a different archive. Older citations retain snippets but cannot reopen replaced revisions.

## Deploy

Use a GitHub repository with frontend/ and backend/ as separate project roots. Run the checks below before publishing. Git ignores secrets, local databases, environments and build artifacts. Use a scoped file list when staging.

**Supabase** — Start with an empty database. Use a TLS-enabled PostgreSQL connection from the Connect dialog with the database password, never the public API key. Use the direct or session pooler endpoint. Ensure vector is available on the role's search path. Run Alembic once per release using the owner connection. Keep the Data API disabled if unused. For production, size the database for source text, vectors, uploaded archives and history.

**Render** — Import render.yaml as a Blueprint. The free configuration runs the migration and one API process with a background queue consumer. Supply DATABASE_URL, the exact HTTPS FRONTEND_ORIGIN and the public HTTPS API_ORIGIN. Store optional provider, SMTP and OAuth secrets in Render. The health path is /health. The free profile has reduced archive limits, hash retrieval and evidence mode. Sleeping instances may delay queued jobs. It is intended for evaluation with small projects.

For production inference use adequately sized compute, install requirements-ai.txt on both services, set EMBEDDING_PROVIDER=sentence-transformers and provision a model cache. Set EMBEDDED_WORKER=false for the web service and run `python -m app.workers.indexing` as a separate long-lived worker from backend/ with identical database, JWT and model settings. Run migrations before rolling out workers. If a worker is interrupted, pending jobs persist and stale leases can be reclaimed after 30 minutes. Use shared rate limits, storage quotas, backup policies, and proxy log redaction before opening registration at scale. The built-in rate limiter is per API process.

**Vercel** — Import the GitHub project with frontend/ as the root and Vite as the preset. Set VITE_API_URL to the public HTTPS backend origin without /api. Rebuild after changing it. The SPA rewrites live in frontend/vercel.json. Do not expose any other secrets as VITE_ variables. A vercel.app build without an API URL displays a setup notice on account pages.

For separate vercel.app and onrender.com origins set COOKIE_CROSS_SITE=true. Browsers may block third-party cookies. For reliable sessions, use sibling custom domains under one registrable domain with COOKIE_CROSS_SITE=false and configure CORS and OAuth to match the final origins. Verify /health, signup, upload, indexing, chat, citation navigation and logout on the deployed origins.

## Verification

```powershell
Set-Location backend
.venv/Scripts/python.exe -m pytest -q
Set-Location ../frontend
npm.cmd test
npm.cmd run build
```

The tests use temporary SQLite storage, offline embeddings, simulated provider responses and browser components. GitHub Actions also runs an isolated PostgreSQL smoke check. To run it manually, point DATABASE_URL at an empty disposable PostgreSQL test database, set ENVIRONMENT=test and EMBEDDED_WORKER=false, migrate, then run `python -m tests.pg_smoke` in backend/. Use the separate RAG evaluation CLI to measure retrieval on your own labeled examples.
