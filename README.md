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

Visit [localhost:5173](http://localhost:5173) and create an account. The [Swagger UI](http://localhost:8000/docs) lists all API endpoints. The [liveness check](http://localhost:8000/health) runs without a database query. Use [readiness](http://localhost:8000/ready) to check database connectivity and schema availability.

Choose **Connect repository**. Preview a public HTTPS GitHub URL and select a branch, or choose **Upload ZIP**. Wait for the status to reach Ready. Try asking which file defines a particular function. Select a citation to inspect the source. Architecture and Change impact show static relationships. Bug investigation accepts a pasted error, description or a text log.

## PostgreSQL and model setup

1. Use an isolated database with pgvector available. For Docker Compose, set POSTGRES_PASSWORD to a random password in the root .env, then run `docker compose up -d db`. Compose binds the database to localhost. For Neon, choose the **development** branch in Connect. Set DATABASE_URL to its pooled PostgreSQL connection and DIRECT_DATABASE_URL to its direct connection. Both URLs must refer to the same branch and database. A local backend/.env.neon overrides backend/.env for development. Production reads process variables only. Never put a connection string in Vite.
2. Copy backend/.env.example to backend/.env. Set DATABASE_URL with the matching URL-encoded password. Generate a private random JWT_SECRET with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Keep it stable across processes. Do not use the placeholder password.
3. From backend/ run the following commands. Migrations create the vector extension, application tables, row-level security and indexes. The API accesses data as the database owner and checks ownership on every repository request. There are no public Data API policies.

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-ai.txt
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000 --no-access-log
```

The example selects Sentence Transformers with 384-dimensional vectors. The first request downloads model weights. Set RERANKER_MODEL to cross-encoder/ms-marco-MiniLM-L-6-v2 for neural reranking. Reindex after changing the embedding model. A dimension change also needs a migration.

For direct Gemini answers, set `LLM_PROVIDER=gemini` and store `GEMINI_API_KEY` on the backend. Use a Google AI Studio Free Tier project with billing disabled. Choose **Gemini answers** in Settings and save. Keep **Evidence only** for confidential code, personal information and sensitive logs. [Google's unpaid service terms](https://aistudio.google.com/docs/terms#unpaid-services) allow product improvement and human review. Switching the generation provider keeps existing indexes intact.

For OpenAI-compatible chat completions, configure `LLM_PROVIDER=openai`, `LLM_MODEL`, `LLM_API_KEY` and optionally `LLM_BASE_URL`. Missing or unverifiable responses fall back to labeled evidence. [Retrieval details and evaluation instructions](docs/RAG.md) describe the ranking, citations and limitations.

## Authentication and privacy

If chat repeats an overview, first check the visible source filters and the response label. **Indexed source matches** indicates an answer assembled from the repository index. A provider failure also displays a diagnostic above those matches. See [model setup and troubleshooting](docs/RAG.md#answers-from-the-index) for details.

- Register a GitHub OAuth app with homepage FRONTEND_ORIGIN and callback `{API_ORIGIN}/api/github/callback`. Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET on the API. Use Settings to link the account. The GitHub OAuth repo scope includes write permissions. The importer only requests repository data. Review that scope before granting it. Disconnecting clears the stored encrypted token. Revoke the app at GitHub to withdraw the upstream grant.
- Password reset links expire in 20 minutes. For HTTPS delivery, configure RESEND_API_KEY and MAIL_FROM with a verified sender on the backend. This option works around [Render Free's outbound SMTP restrictions](https://render.com/docs/free). On hosts with SMTP access, set MAIL_FROM, SMTP_HOST, SMTP_PORT and, when required, SMTP_USER and SMTP_PASSWORD. The SMTP server must support STARTTLS. If both options are configured, HTTPS takes precedence. Settings shows whether delivery is configured. Logout revokes the user's sessions on every device.
- Import only code you are allowed to store and share. Remove credentials first. Uploaded ZIP bytes, **including excluded files**, remain in PostgreSQL for reindexing. GitHub archives are processed in memory. Disconnecting GitHub or losing upstream access does not purge previously imported code. Delete the repository in CodeMind to remove the snapshot, messages, investigations and related data. Account for backup retention separately.
- Accounts start in evidence mode. To enable external generation, first configure the server model and then opt in under Settings. The provider may receive the question or bug report, part of the previous question, and relevant source excerpts with metadata. Redaction is best effort. Keep sensitive logs out of the app. Choose evidence only to stop sending future requests to the model.
- The default limits are 20 MiB compressed, 80 MiB expanded, 3,000 eligible files, 500,000 bytes per file and 20,000 chunks. Only UTF-8 text in supported formats is indexed. Only stored and deflated, unencrypted ZIP entries are supported. Custom glob patterns supplement built-in exclusions. Branch selection lists the default plus up to 100 branches.
- Python, JavaScript, JSX, TypeScript and TSX have syntax-aware parsing. Other supported text uses bounded fallback chunks. Static call names, routes, models and test links can be incomplete. Investigations do not run fixes. Reindex checks GitHub for changes. Upload a new ZIP for a different archive. Older citations retain snippets but cannot reopen replaced revisions.

## Deploy

Use a GitHub repository with frontend/ and backend/ as separate project roots. Run the checks below before publishing. Git ignores secrets, local databases, environments and build artifacts. Use a scoped file list when staging.

**Neon PostgreSQL** — Use the existing project in AWS Singapore and choose the target branch. The API and worker use the pooled URL, while Alembic uses the direct endpoint. Both require verified TLS, hostname checks and channel binding on Neon. Test migrations on development first. Revision 0001 initializes the extension and schema. Revision 0002 indexes the existing 384-dimensional vectors using cosine HNSW without changing stored values. Keep the database owner URLs on the backend. Application tables use default-deny RLS for unprivileged roles. The owner bypasses RLS, so FastAPI scopes every resource lookup and retrieval to the signed-in account. Authentication uses the application's Argon2 hashes, HTTP-only cookies and revocable sessions. The app does not depend on a managed identity provider or a browser database client.

**Render** — Configure a single free Python web service rooted at backend/ using the commands in render.yaml. The Blueprint is a template for new deployments. Do not import it again if the service already exists. Supply DATABASE_URL, DIRECT_DATABASE_URL, a persistent random JWT_SECRET, FRONTEND_ORIGIN and API_ORIGIN. Keep provider, mail and OAuth settings in Render environment variables. Use /health for probes. The embedded queue wakes after commits and checks unfinished jobs on startup, allowing an idle database to suspend. Cold starts can delay initial requests.

The free service uses a quantized CPU build of Sentence Transformers MiniLM through ONNX Runtime. Model artifacts are pinned and verified at build time. Defaults limit projects to 4 MiB compressed, 8 MiB expanded and 250 eligible files. Watch database storage and compute consumption for uploaded archives, vectors and chat history. A full quota can interrupt service. Set LLM_PROVIDER and credentials separately for generation. Evidence mode works without a generation provider.

For larger installations, set EMBEDDED_WORKER=false and run `python -m app.workers.indexing` as a separate long-lived worker from backend/ with identical database, JWT and model settings. The standalone worker polls continuously and will keep a serverless database active. Use the single-process embedded worker on the free plan. Run migrations before rolling out workers. Interrupted jobs persist and stale leases can be reclaimed after 30 minutes. Add shared rate limits, storage quotas, backup policies and proxy log redaction before opening registration at scale. The built-in rate limiter is per API process.

**Vercel** — Import frontend/ as a Vite project. For the same-origin setup, set VITE_API_URL to `/` and point the /api rewrite in frontend/vercel.json at **your** Render service. Change this destination when forking. Set FRONTEND_ORIGIN and API_ORIGIN to the canonical Vercel HTTPS origin and COOKIE_CROSS_SITE=false. The GitHub OAuth callback then uses the same origin. Rebuild after changing Vite variables. Never use a VITE_ variable for credentials.

If calling Render directly across sites, set VITE_API_URL and API_ORIGIN to the HTTPS Render origin without /api and COOKIE_CROSS_SITE=true. Browsers may block third-party cookies. Verify /ready, signup, upload, indexing, chat, citation navigation and logout on the deployed origins.

## Verification

```powershell
Set-Location backend
.venv/Scripts/python.exe -m pytest -q
Set-Location ../frontend
npm.cmd test
npm.cmd run build
```

The tests use temporary SQLite storage, offline embeddings, simulated provider responses and browser components. GitHub Actions also runs an isolated PostgreSQL smoke check. To run it manually, point DATABASE_URL at an empty disposable PostgreSQL test database, set ENVIRONMENT=test and EMBEDDED_WORKER=false, migrate, then run `python -m tests.pg_smoke` in backend/. Use the separate RAG evaluation CLI to measure retrieval on your own labeled examples.
