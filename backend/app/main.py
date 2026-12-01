from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.router import api_router
from app.core.config import settings
from app.db.migrate import run_pending_migrations
from app.db.session import engine


@asynccontextmanager
async def lifespan(_: FastAPI):
    run_pending_migrations()
    yield


app = FastAPI(title="PI Follow-up Tracker API", lifespan=lifespan)

_SECURITY_HEADERS = {
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.cors_allowed_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Register after CORSMiddleware so this runs outermost (including CORS preflight responses).
@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:
    response = await call_next(request)
    for header, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    if settings.environment != "development" and is_https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response

app.include_router(api_router)


@app.get("/api/health")
def health(response: Response) -> dict:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "db": "connected"}
    except Exception:
        response.status_code = 500
        return {"status": "error", "db": "unreachable"}
