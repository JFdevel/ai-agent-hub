"""HTTP-клиенты проектов. Хаб входит в каждый как обычный пользователь — сами проекты не меняются.

Вход происходит при первом запросе и повторяется один раз, если сессия умерла (401).
"""

import asyncio
from typing import Any

import httpx


class ServiceError(Exception):
    """Проект ответил ошибкой или недоступен. Текст — для человека."""


class Service:
    name = "service"

    def __init__(self, base_url: str, login: str, password: str, transport: httpx.AsyncBaseTransport | None = None):
        self.login_name = login
        self.password = password
        self.http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=httpx.Timeout(20, connect=5), transport=transport)
        self._lock = asyncio.Lock()
        self._authed = False

    async def close(self) -> None:
        await self.http.aclose()

    async def request(self, method: str, path: str, **kw: Any) -> Any:
        for attempt in (1, 2):
            if not self._authed:
                await self._ensure_login()
            try:
                r = await self.http.request(method, path, headers=self.headers(), **kw)
            except httpx.HTTPError as e:
                raise ServiceError(f"{self.name} недоступен: {e!r}") from e
            if r.status_code == 401 and attempt == 1:
                self._authed = False
                continue
            break
        if r.is_error:
            raise ServiceError(self.problem(r))
        return r.json() if r.content else None

    async def stream(self, path: str, **kw: Any) -> httpx.Response:
        """GET потоком — для файлов. Ответ закрывает вызывающий: `await response.aclose()`."""
        for attempt in (1, 2):
            if not self._authed:
                await self._ensure_login()
            try:
                r = await self.http.send(self.http.build_request("GET", path, headers=self.headers(), **kw), stream=True)
            except httpx.HTTPError as e:
                raise ServiceError(f"{self.name} недоступен: {e!r}") from e
            if r.status_code == 401 and attempt == 1:
                await r.aclose()
                self._authed = False
                continue
            break
        if r.is_error:
            await r.aread()
            await r.aclose()
            raise ServiceError(self.problem(r))
        return r

    async def get(self, path: str, **kw: Any) -> Any:
        return await self.request("GET", path, **kw)

    async def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return await self.request("POST", path, json=json, **kw)

    async def _ensure_login(self) -> None:
        async with self._lock:
            if self._authed:
                return
            try:
                await self.do_login()
            except httpx.HTTPError as e:
                raise ServiceError(f"{self.name} недоступен: {e!r}") from e
            self._authed = True

    async def do_login(self) -> None:
        raise NotImplementedError

    def headers(self) -> dict[str, str]:
        return {}

    def problem(self, r: httpx.Response) -> str:
        try:
            body = r.json()
        except ValueError:
            return f"{self.name}: HTTP {r.status_code}"
        detail = body.get("detail") if isinstance(body, dict) else None
        return f"{self.name}: {detail}" if isinstance(detail, str) else f"{self.name}: HTTP {r.status_code}"


class Newera(Service):
    """newera: bearer-токен владельца, API /api/v1, ошибки — RFC 9457."""

    name = "newera"

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self._token: str | None = None

    async def do_login(self) -> None:
        r = await self.http.post(
            "/api/v1/auth/login", json={"login": self.login_name, "password": self.password, "client": "hub"}
        )
        if r.is_error:
            raise ServiceError(f"newera: вход не удался ({r.status_code})")
        self._token = r.json()["token"]

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    def problem(self, r: httpx.Response) -> str:
        """Правило newera — по-русски, по её стабильному коду; незнакомый код — её же detail."""
        try:
            p = r.json()
        except ValueError:
            p = None
        text = NEWERA_PROBLEMS.get(p.get("code")) if isinstance(p, dict) else None
        if text is None:
            return super().problem(r)
        try:
            return "newera: " + text.format(**{k: p.get(k, "?") for k in ("active", "limit", "need", "available", "until")})
        except (KeyError, IndexError, ValueError):
            return "newera: " + text


# Те же тексты, что в вебе newera (web/src/api/client.ts)
NEWERA_PROBLEMS = {
    "cooldown_active": "идея ещё остывает — до {until}",
    "wip_limit_reached": "все слоты заняты ({active} из {limit}): сначала закончите, поставьте на паузу или бросьте "
                         "другой проект",
    "blocked_limit_reached": "ждут уже {active} из {limit} допустимых: дождитесь одного или бросьте его",
    "resume_first": "есть проект, к которому пора вернуться: свободный слот сначала его",
    "money_pool_exceeded": "не хватает денег в месячном бюджете: нужно {need} ₽, свободно {available} ₽",
    "hours_pool_exceeded": "не хватает часов в неделе: нужно {need} ч, свободно {available} ч",
    "invalid_blocker": "проверьте ожидание: описание, дата не в прошлом и не дальше года, стоимость от нуля",
    "blocker_closed": "это ожидание уже закрыто",
    "invalid_expense": "расход: сумма больше нуля, дата не в будущем и не раньше чем год назад",
    "missing_definition_of_done": "опишите, что будет существовать, когда проект готов",
    "invalid_due_date": "срок не может быть в прошлом",
    "due_date_too_far": "слишком далёкий срок: большую идею разрежьте на этапы — каждый отдельным проектом",
    "invalid_hours": "часов в неделю — от 1 до 168",
    "invalid_money": "бюджет — ноль или больше",
    "invalid_title": "название — от 1 до 200 символов",
    "reason_required": "напишите причину: по ним видно, что мешает доводить дела до конца",
    "invalid_transition": "такой переход для проекта невозможен",
    "invalid_idea_transition": "такое действие с идеей невозможно",
    "idea_not_promotable": "эту идею уже нельзя превратить в проект",
    "project_not_editable": "завершённый проект не редактируется",
    "invalid_step": "шаг — от 1 до 200 символов",
    "too_many_steps": "не больше 20 шагов: если их больше, проект слишком велик — разрежьте его на этапы",
    "use_extension": "срок начатого проекта переносится только продлением: один раз и не больше чем на неделю",
    "extension_used": "продление уже использовано: остаётся доделать с тем, что есть, или отпустить",
    "invalid_extension": "новый срок — позже текущего, не в прошлом и не дальше чем на 7 дней",
    "no_next_action": "следующий шаг не задан",
    "invalid_next_action": "следующий шаг: текст до 500 символов, время — от сейчас до двух месяцев вперёд",
    "stale_version": "проект только что изменился — повторите",
    "not_found": "не найдено",
    "invalid_settings": "значение вне допустимых пределов или неизвестный часовой пояс",
    "validation_failed": "проверьте введённые данные",
}


class Orcestr(Service):
    """orcestr: сессия в cookie и обязательный заголовок X-Orcestr. У пользователя хаба не должно быть TOTP."""

    name = "orcestr"
    COOKIE = "orcestr_session"

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self._session: str | None = None

    async def do_login(self) -> None:
        r = await self.http.post(
            "/api/login", json={"username": self.login_name, "password": self.password}, headers={"X-Orcestr": "1"}
        )
        if r.status_code == 401 and r.content and r.json().get("need_code"):
            raise ServiceError("orcestr: у пользователя хаба включён TOTP — заведите отдельного без него")
        if r.is_error:
            raise ServiceError(f"orcestr: вход не удался ({r.status_code})")
        # Cookie берём вручную: с флагом Secure httpx не отправил бы его по http://127.0.0.1
        self._session = r.cookies.get(self.COOKIE)
        if not self._session:
            raise ServiceError("orcestr: вход без cookie сессии")

    def headers(self) -> dict[str, str]:
        h = {"X-Orcestr": "1"}
        if self._session:
            h["Cookie"] = f"{self.COOKIE}={self._session}"
        return h


class BotClient(Service):
    """JSON-API бота (кружочки, пересказ): постоянный bearer-токен, входить не нужно."""

    def __init__(self, name: str, base_url: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(base_url, "", "", transport=transport)
        self.name = name
        self._token = token
        # Пересказ за неделю модель пишет минуту-другую
        self.http.timeout = httpx.Timeout(180, connect=5)

    async def do_login(self) -> None:
        pass

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    async def delete(self, path: str, **kw: Any) -> Any:
        return await self.request("DELETE", path, **kw)
