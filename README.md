# Hub

Один вход во все проекты. Каждый проект — модуль, каждое действие — инструмент.

## Запуск

```bash
cp .env.example .env        # логин и пароль владельца
docker compose up -d --build
```

Открыть http://127.0.0.1:8100. Второй фактор:

```bash
docker compose exec hub python -m hub totp on
```

## Проекты

Раздел появляется, когда в `.env` задан адрес проекта (см. `.env.example`):

- **newera** — `NEWERA_URL` и логин/пароль владельца newera. Сама newera не меняется. В хабе она целиком:
  доска, идеи и ворота («В проект»), страница проекта (план, следующий шаг со временем, шаги, ожидания, расходы,
  продление, журнал), недельный обзор и настройки. Правила остаются в newera, её отказы хаб пересказывает по-русски.
  В её вебе — только смена пароля и привязка её Telegram-бота (напоминания).
- **orcestr** — `ORCESTR_URL` и отдельный пользователь-админ без TOTP:
  `python -m orcestr user add hub --role admin --generate`. Действия хаба видны в аудите orcestr под этим именем.
- **Боты** — `CIRCLES_URL`/`CIRCLES_TOKEN` (кружочки, tgbotvieomassange `admin/api.py`) и `SUMMARY_URL`/`SUMMARY_TOKEN`
  (пересказ чата, summarizetgbot `bot/api.py`). Токен общий: у бота он `HUB_API_TOKEN`. На сервере хаб — в сетях
  compose обоих ботов, портов наружу нет. Модерация присланных кружков остаётся в Telegram.
- **Учёба** — через узел на ПК (ниже).
- **Ночник** — всегда: телефон привязывается QR-кодом из раздела и каждое утро сам присылает итоги ночей
  (`POST /api/ingest/night`, свой токен; хаб хранит sha256). Новый QR отвязывает прежний телефон.

Из контейнера проекты на той же машине доступны как `http://host.docker.internal:<порт>`.

## Разработка

```bash
cd server
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
HUB_SECURE_COOKIE=false HUB_OWNER_LOGIN=me HUB_OWNER_PASSWORD=... .venv/Scripts/python -m hub serve
.venv/Scripts/python -m pytest
```

Веб: `cd web && npm install && npm run dev` (http://localhost:5173, `/api` проксируется на 8100).
Изменили API — обновите контракт: `python -m hub openapi ../web/openapi.json` (тест проверяет, что он свежий).

## Инструменты

Действие описывается один раз в `server/hub/modules/<проект>.py`:

```python
class NewIdea(BaseModel):
    text: str = Field(title="Текст")

def register(reg: Registry) -> None:
    @reg.tool("newera.idea", "Новая идея", "write")
    async def idea(ctx: Ctx, args: NewIdea) -> dict:
        """Записать идею во входящие newera."""
        ...
```

Из этого получаются палитра ⌘K с формой, `POST /api/tools/newera.idea`, инструмент агента и MCP.
Модуль подключается строкой в `server/hub/modules/__init__.py`.

Правило:
- `read` выполняется сразу;
- `write` от владельца выполняется сразу;
- `write` от агента, MCP или бота ждёт подтверждения на экране «Сегодня».

Всё, кроме чтения самим владельцем, попадает в журнал. Поля с `json_schema_extra={"writeOnly": True}`
(значения `.env`) пишутся туда без значения.

## Агент

В Ctrl+K: если команда не нашлась, последний пункт — «Спросить агента». Агент ([server/hub/agent.py](server/hub/agent.py))
видит те же инструменты реестра и ходит от имени `agent`: читает сразу, а каждая запись становится
подтверждением — кнопки прямо в ответе и на «Сегодня». Модель — `LLM_*` в `.env` (см. `.env.example`),
те же переменные, что у summarizetgbot. Секретов агент не видит: значения `.env` только маской,
раскрыть их можно лишь в вебе.

## Голос

Кнопка 🎙 в ⌘K и в разговоре с агентом: сказанное становится вопросом агенту («новая идея: …», «что с ботами»).
`POST /api/speech` (тело — сам звук) расшифровывает whisper на ПК через узел, если он в сети, иначе облачный
whisper на ключе агента (`SPEECH_MODEL`). Звук нигде не сохраняется. Голосовые в Telegram — так же.

## MCP

`POST /mcp` — тот же реестр для Claude Code и других MCP-клиентов (streamable HTTP, ответы JSON). Ходит от имени
`mcp`: чтение сразу, запись — подтверждение в хабе. Токен — только у клиента, в `.env` — его sha256:

```bash
claude mcp add --transport http hub https://hub.example.com/mcp --header "Authorization: Bearer <токен>"
```

## Telegram

Бот хаба ([server/hub/telegram.py](server/hub/telegram.py)) — бывший пульт orcestr (тот же токен, `deploy/connect.sh … orcestr`): `HUB_TG_TOKEN` и
`HUB_TG_OWNER_ID`. Тот же агент текстом и голосом, записи — кнопками «Подтвердить / Отклонить», `/today`,
`/pending`, `/new`. Новые строки «Сегодня» уровня warning и выше приходят сами, один раз;
`HUB_TG_QUIET=orcestr` — тревоги серверов шлёт сам orcestr. Кнопки под ними («тишина», «логи», «рестарт») он
только рисует: нажатие приходит хабу, тишина ставится сразу, рестарт — через «Подтвердить». Остальным бот не отвечает.

Утром (`HUB_TG_DIGEST=09:00` по `HUB_TZ=Europe/Moscow`; `off` — выключить) — «Сегодня» одним сообщением:
тревоги, долги, следующие шаги, прошлая ночь, сколько ждёт подтверждения. `/idea текст` или голосом
«идея: …» — идея в newera без модели, через ту же кнопку. Агенту — `night.summary`: в какие вечера срывается
цель Ночника и на какие приложения уходит время.

## Неделя (память)

Раз в час каждый модуль отдаёт свои цифры (`@reg.gauge` рядом с `@reg.feed`): долги по учёбе, проекты без шага,
сделанные шаги, тревоги серверов, ждущие подтверждения. Хаб пишет их в `daily` по дням (`HUB_TZ`), последний замер
дня и есть итог дня; ПК выключен — цифр учёбы за этот час нет, остаётся прошлый замер. Ночи берутся из Ночника как есть.

Раз в неделю (`HUB_REVIEW=sun 20:00`, `off` — выключить) агент пишет обзор: неделя против прошлой, «было → стало»,
ночи, что сделано через хаб, и одно-два действия на следующую. Обзор хранится (`reviews`) и приходит в Telegram;
хаб лежал в час обзора — допишет в течение суток. Без модели — те же цифры без текста.

Раздел «Неделя», `/week` в Telegram; агенту — `week.history`, `week.overview`, `week.reviews`, `week.review_now`.

## Узел на ПК

[node/hubnode.py](node/hubnode.py) — то, что живёт на ПК: копии бэкапов баз вне сервера, раздел «Учёба» (mgtu)
и расшифровка речи (whisper).
Только стандартная библиотека Python, портов не открывает: держит к хабу long-poll `GET /api/node/calls`,
выполняет вызовы и отвечает; раз в час качает новые снимки бэкапов, проверяет размер и gzip и отчитывается.
Где лежат копии и когда узел был на связи — в «Серверы» → «Бэкапы»; долгое молчание — в «Сегодня».
ПК выключен — «Учёба» пишет «ПК не в сети», остальной хаб работает.

```bash
python node/hubnode.py init https://hub.example.com   # → строка HUB_NODE_TOKEN_SHA256=… в .env сервера
python node/hubnode.py run                             # вызовы + бэкапы раз в час; sync — только бэкапы, один раз
```

Настройки и токен — `%LOCALAPPDATA%\hubnode\config.json`: `dir` (по умолчанию `~/Backups/hub`), `keep`
(сколько снимков задания хранить, 14) и `"mgtu": {"dir": "<path-to-study-module>"}` — узел запускает
`hub_api.py` питоном из `.venv` mgtu. Whisper — [node/whisper_worker.py](node/whisper_worker.py) питоном
venv v2t (faster-whisper; для видеокарты — `pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"` туда же).
Необязательно: `"whisper": {"python": "…/v2t/venv/Scripts/python.exe", "model": "large-v3", "device": "auto"}`.
Модель грузится при первом голосовом (~20 с) и выгружается после 10 минут тишины. Запуск при входе — задачей Windows:

```bash
schtasks /Create /SC ONLOGON /TN hubnode /TR '"<path-to-pythonw.exe>" "<path-to-repo>/node/hubnode.py" run' /F
```

`pythonw` — без окна; путь к нему — `py -3 -c "import sys; print(sys.executable)"` (рядом с python.exe).

Зеркала каталогов (например, видео кружочков) orcestr наружу не отдаёт — на ПК только базы.

## Продакшен

Запускается за reverse proxy (Caddy/Nginx) в Docker Compose; `.env` и `data/` хранятся на сервере вне репозитория.
