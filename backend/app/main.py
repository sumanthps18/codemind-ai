import logging
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import architecture, assistant, auth, github, repositories
from app.config import settings
from app.db import engine, sqlite
from app.models import Base
from app.rag.provider import is_gateway
from app.workers import indexing

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app):
    if sqlite:
        Base.metadata.create_all(engine)
    if settings.production and settings.model_preference == "gemini":
        logging.getLogger("uvicorn.error").info("Direct Gemini generation configured")
    elif settings.production and settings.model_preference == "model":
        # Safe routing diagnostic. Never write a configured URL, model name or key.
        logging.getLogger("uvicorn.error").info(
            "Generation configured, Vercel Gateway routing=%s", is_gateway()
        )
    stop = threading.Event()
    if settings.embedded_worker:
        worker = threading.Thread(
            target=indexing.run_worker, args=(stop,), kwargs={"embedded": True}, daemon=True
        )
        worker.start()
    try:
        yield
    finally:
        stop.set()
        if settings.embedded_worker:
            indexing.worker_wake.set()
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


class BodyLimit:
    """Check early when possible, and count actual bytes before FastAPI parses them."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)

        cap = (
            settings.max_upload_mb * 1024**2 + 65536  # Multipart headers and exclusions
            if scope["path"] == "/api/repositories/upload"
            else 512 * 1024
        )
        headers = Headers(scope=scope)
        lengths = headers.getlist("content-length")
        transfers = headers.getlist("transfer-encoding")
        if (
            len(lengths) > 1
            or (lengths and not lengths[0].isdecimal())
            or (transfers and (lengths or len(transfers) > 1 or transfers[0].lower() != "chunked"))
        ):
            error = JSONResponse({"detail": "Invalid request framing."}, status_code=400)
            return await error(scope, receive, send)
        detail = "Request exceeds size limit."
        if lengths and (len(lengths[0]) > 10 or int(lengths[0]) > cap):
            return await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)

        remaining = cap

        async def bounded_receive() -> Message:
            nonlocal remaining
            message = await receive()
            if message["type"] == "http.request":
                remaining -= len(message.get("body", b""))
                if remaining < 0:
                    raise HTTPException(413, detail)
            return message

        await self.app(scope, bounded_receive, send)


app.add_middleware(BodyLimit)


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
async def health():
    """Process liveness. Frequent platform probes should not wake a sleeping database."""
    return {"status": "ok"}


@app.get("/ready")
def ready():
    """On-demand database and schema check."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM users LIMIT 1"))
    except SQLAlchemyError:
        raise HTTPException(503, "Database is not ready.") from None
    return {"status": "ok"}
