"""python -m hub serve | owner | totp | openapi"""

import argparse
import asyncio
import getpass
import json
import logging
import sys
from pathlib import Path

from . import auth, security
from .config import Settings
from .db import DB


def main() -> None:
    parser = argparse.ArgumentParser(prog="hub")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="запустить сервер")
    sub.add_parser("owner", help="задать логин и пароль владельца")
    totp = sub.add_parser("totp", help="включить или выключить второй фактор")
    totp.add_argument("action", choices=["on", "off"])
    oa = sub.add_parser("openapi", help="записать контракт API")
    oa.add_argument("out", nargs="?", default="-")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx пишет каждый запрос с полным URL, а в URL Bot API — токен бота
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings.from_env()

    if args.cmd == "serve":
        import uvicorn

        from .app import create_app

        uvicorn.run(create_app(settings), host=settings.host, port=settings.port, proxy_headers=True)
    elif args.cmd == "owner":
        asyncio.run(_owner(settings))
    elif args.cmd == "totp":
        asyncio.run(_totp(settings, args.action == "on"))
    elif args.cmd == "openapi":
        _openapi(settings, args.out)


async def _owner(settings: Settings) -> None:
    login = input("Логин: ").strip()
    password = getpass.getpass("Пароль: ")
    if problem := security.password_problem(password):
        sys.exit(problem)
    if getpass.getpass("Ещё раз: ") != password:
        sys.exit("пароли не совпадают")
    db = await DB.open(settings.db_path)
    await auth.set_owner(db, login, password)
    await db.close()
    print("Готово")


async def _totp(settings: Settings, enable: bool) -> None:
    db = await DB.open(settings.db_path)
    row = await db.one("SELECT id, login FROM users LIMIT 1")
    if row is None:
        sys.exit("сначала: python -m hub owner")
    if not enable:
        await db.run("UPDATE users SET totp_secret = NULL WHERE id = ?", row["id"])
        await db.close()
        print("Готово")
        return
    secret = security.new_totp_secret()
    uri = security.totp_uri(secret, row["login"])
    import segno

    segno.make(uri).terminal(compact=True)
    print(uri)
    code = input("Код из приложения: ")
    if not security.verify_totp(secret, code):
        await db.close()
        sys.exit("код не подошёл")
    await db.run("UPDATE users SET totp_secret = ? WHERE id = ?", secret, row["id"])
    await db.close()
    print("Готово")


def _openapi(settings: Settings, out: str) -> None:
    from .app import create_app

    text = json.dumps(create_app(settings).openapi(), ensure_ascii=False, indent=2) + "\n"
    if out == "-":
        sys.stdout.write(text)
    else:
        Path(out).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
