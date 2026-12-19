import logging
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import architecture, assistant, auth, github, repositories
from app.config import settings
from app.db import engine, sqlite
from app.models import Base
from app.workers.indexing import run_worker

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app):
    if sqlite:
        Base.metadata.create_all(engine)
    stop = threading.Event()
    if settings.embedded_worker:
        worker = threading.Thread(target=run_worker, args=(stop,), daemon=True)
        worker.start()
    yield
    stop.set()
    if settings.embedded_worker:
        worker.join(timeout=3)
    engine.dispose()


app = FastAPI(title="CodeMind AI", version="1.0", lifespan=lifespan)
for route in (auth, github, repositories, architecture, assistant):
    app.include_router(route.router, prefix="/api")

windows = defaultdict(deque)
origins = {settings.frontend_origin, settings.api_origin}
if not settings.production:
    origins.update({"http://127.0.0.1:5173", "http://localhost:5173"})


def limited(request):
    path = request.url.path
    auth_post = path.startswith("/api/auth/") and request.method in ("POST", "PATCH")
    costly = path.endswith("/index") or path in (
        "/api/chat",
        "/api/bugs/investigate",
        "/api/repositories/upload",
        "/api/repositories/connect",
        "/api/repositories/preview",
    )
    category, limit = (
        ("account", 20) if auth_post else ("compute", 30) if costly else ("general", 300)
    )
    now = time.monotonic()
    if len(windows) > 4096:
        for key in list(windows):
            if not windows[key] or windows[key][-1] < now - 60:
                windows.pop(key)
    bucket = windows[(request.client.host if request.client else "", category)]
    while bucket and bucket[0] <= now - 60:
        bucket.popleft()
    if len(bucket) >= limit:
        return True
    bucket.append(now)
    return False


@app.middleware("http")
async def guard(request: Request, call_next):
    def fail(code, msg):
        return JSONResponse({"detail": msg}, status_code=code)

    if request.method not in ("OPTIONS", "GET", "HEAD"):
        origin = request.headers.get("origin")
        if (origin and origin not in origins) or (
            not origin and request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return fail(403, "Origin is not allowed.")
        cap = (
            settings.max_upload_mb * 1024**2 + 65536
            if request.url.path == "/api/repositories/upload"
            else 512 * 1024
        )
        length = request.headers.get("content-length")
        if request.method in ("POST", "PUT", "PATCH") and length is None:
            return fail(411, "Content-Length required.")
        if request.headers.get("transfer-encoding") or (
            length and (not length.isdecimal() or len(length) > 10 or int(length) > cap)
        ):
            return fail(413, "Request exceeds size limit.")
    if settings.environment != "test" and request.url.path.startswith("/api/") and limited(request):
        return fail(429, "Too many requests. Try again in a minute.")
    try:
        response = await call_next(request)
    except Exception as exc:
        logging.getLogger(__name__).error("Request failed (%s)", type(exc).__name__)
        if settings.environment == "test":
            raise
        return fail(500, "Unable to complete this request.")
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        }
    )
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    # Never echo raw input (passwords, reset tokens or source) in validation responses.
    return JSONResponse(
        {"detail": [{"msg": e["msg"], "loc": list(e["loc"])} for e in exc.errors()]},
        status_code=422,
    )


@app.get("/health")
def health():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1 FROM users LIMIT 1"))
    return {"status": "ok"}
