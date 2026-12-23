"""Вход владельца: пароль + TOTP, сессия в httpOnly cookie."""

import time
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from . import security
from .db import DB

COOKIE = "hub_session"
router = APIRouter(prefix="/api", tags=["auth"])
throttle = security.LoginThrottle()


class Me(BaseModel):
    login: str
    totp: bool


class Login(BaseModel):
    login: str
    password: str
    code: str = ""


def get_db(request: Request) -> DB:
    return request.app.state.db


async def session_user(request: Request, db: DB) -> Me | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    now = time.time()
    row = await db.one(
        "SELECT s.created_at, s.seen_at, u.login, u.totp_secret FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ?",
        security.token_hash(token),
    )
    if row is None or now - row["created_at"] > security.SESSION_TTL or now - row["seen_at"] > security.SESSION_IDLE:
        return None
    # Не пишем в БД на каждый запрос: раз в минуту достаточно для idle-таймаута
    if now - row["seen_at"] > 60:
        await db.run("UPDATE sessions SET seen_at = ? WHERE token_hash = ?", now, security.token_hash(token))
    return Me(login=row["login"], totp=bool(row["totp_secret"]))


async def current_user(request: Request, db: DB = Depends(get_db)) -> Me:
    user = await session_user(request, db)
    if user is None:
        raise HTTPException(401)
    return user


@router.get("/auth/check", include_in_schema=False)
async def check(request: Request, db: DB = Depends(get_db)) -> Response:
    """Для Caddy forward_auth перед соседними сайтами: 204 — пускать, иначе — на вход в хаб и обратно."""
    if await session_user(request, db) is not None:
        return Response(status_code=204)
    public = request.app.state.settings.public_url
    if not public:
        return Response(status_code=401)
    h = request.headers
    back = f"{h.get('x-forwarded-proto', 'https')}://{h.get('x-forwarded-host', '')}{h.get('x-forwarded-uri', '/')}"
    return RedirectResponse(f"{public}/?{urlencode({'next': back})}", status_code=302)


@router.post("/login", response_model=Me)
async def login(body: Login, request: Request, response: Response, db: DB = Depends(get_db)) -> Me:
    ip = request.client.host if request.client else "?"
    if wait := throttle.blocked(ip, body.login):
        raise HTTPException(429, headers={"Retry-After": str(int(wait) + 1)})

    row = await db.one("SELECT id, login, password_hash, totp_secret FROM users WHERE login = ?", body.login)
    ok = security.verify_password(body.password, row["password_hash"] if row else security.DUMMY_HASH)
    if ok and row and row["totp_secret"]:
        ok = security.verify_totp(row["totp_secret"], body.code)
    if not (ok and row):
        throttle.fail(ip, body.login)
        raise HTTPException(401)

    throttle.success(ip, body.login)
    token, digest = security.new_session_token()
    now = time.time()
    await db.run("INSERT INTO sessions (token_hash, user_id, created_at, seen_at) VALUES (?, ?, ?, ?)", digest, row["id"], now, now)
    response.set_cookie(
        COOKIE, token, max_age=security.SESSION_TTL, httponly=True, samesite="strict",
        secure=request.app.state.settings.secure_cookie, path="/",
        domain=request.app.state.settings.cookie_domain,
    )
    return Me(login=row["login"], totp=bool(row["totp_secret"]))


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: DB = Depends(get_db)) -> None:
    if token := request.cookies.get(COOKIE):
        await db.run("DELETE FROM sessions WHERE token_hash = ?", security.token_hash(token))
    response.delete_cookie(COOKIE, path="/", domain=request.app.state.settings.cookie_domain)


@router.get("/me", response_model=Me)
async def me(user: Me = Depends(current_user)) -> Me:
    return user


async def set_owner(db: DB, login: str, password: str) -> None:
    """Владелец один: новая пара логин/пароль заменяет старую, сессии сбрасываются."""
    digest = security.hash_password(password)
    row = await db.one("SELECT id FROM users LIMIT 1")
    if row is None:
        await db.run("INSERT INTO users (login, password_hash, created_at) VALUES (?, ?, ?)", login, digest, time.time())
    else:
        await db.run("UPDATE users SET login = ?, password_hash = ? WHERE id = ?", login, digest, row["id"])
        await db.run("DELETE FROM sessions")
