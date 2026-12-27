from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from itsdangerous import URLSafeTimedSerializer

from .db import db_conn, get_secret_key

SESSION_COOKIE = "gb_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days

_serializer: URLSafeTimedSerializer | None = None


def _get_serializer() -> URLSafeTimedSerializer:
    global _serializer
    if _serializer is None:
        _serializer = URLSafeTimedSerializer(get_secret_key(), salt="gb-session-v1")
    return _serializer


def current_user(request: Request) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    try:
        data = _get_serializer().loads(token, max_age=SESSION_MAX_AGE)
        uid = int(data.get("uid", 0))
    except Exception:
        return None
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(row) if row else None


def require_user(request: Request) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Oturum gerekli")
    return user


def set_session_cookie(resp: JSONResponse, user_id: int, request: Request) -> None:
    token = _get_serializer().dumps({"uid": user_id})
    is_https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=is_https,
    )
