import { useLayoutEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import type { Access, Checkout, DeployKey, Line } from "../api/orcestr";
import { useRead, useWrite } from "../api/queries";
import { Title } from "../components/Title";

/** Мастер нового бота: ключ → Deploy keys в GitHub → доступ → код → .env → автодеплой. Шаги открываются по очереди. */
export function OrcestrNewBot() {
  const { server = "" } = useParams();
  const [id, setId] = useState("");
  const [repo, setRepo] = useState("");
  const [branch, setBranch] = useState("main");
  const [branchTouched, setBranchTouched] = useState(false);
  const [key, setKey] = useState<DeployKey | null>(null);
  const [access, setAccess] = useState<Access | null>(null);
  const [code, setCode] = useState<Checkout | null>(null);
  const [env, setEnv] = useState("");
  const [envSaved, setEnvSaved] = useState(false);
  const [timeout, setTimeoutS] = useState(150);
  const [unit, setUnit] = useState<string | null>(null);

  const makeKey = useWrite("orcestr.newbot_key");
  const check = useWrite("orcestr.newbot_check");
  const clone = useWrite("orcestr.newbot_clone");
  const saveEnv = useWrite("orcestr.newbot_env");
  const install = useWrite("orcestr.newbot_install");
  const bot = { server, id: id.trim(), repo: repo.trim() };
  // Ошибку шага показывает сама мутация (x.error) — промис глушим, чтобы не было необработанного отказа
  const step = (fn: () => Promise<unknown>) => () => void fn().catch(() => undefined);

  // Поменяли id или репозиторий — ключ был для других, начинаем заново
  const edit = (set: (v: string) => void) => (e: React.ChangeEvent<HTMLInputElement>) => {
    set(e.target.value);
    setKey(null);
    setAccess(null);
    setCode(null);
    setEnvSaved(false);
    setUnit(null);
  };

  return (
    <section className="newbot">
      <Title module="orcestr">
        <Link to="/orcestr" className="muted">
          Серверы
        </Link>
        <span className="muted">/</span>
        <Link to={`/orcestr/${server}`} className="muted">
          {server}
        </Link>
        <span className="muted">/</span>
        Новый бот
      </Title>

      <div className="group form">
        <label>
          id
          <input className="mono" value={id} onChange={edit(setId)} placeholder="mybot" maxLength={41} spellCheck={false} />
        </label>
        <label>
          Репозиторий
          <input
            className="mono"
            value={repo}
            onChange={edit(setRepo)}
            placeholder="git@github.com:JFdevel/mybot.git"
            spellCheck={false}
          />
        </label>
        <label>
          Ветка
          <input
            className="mono"
            value={branch}
            onChange={(e) => {
              setBranch(e.target.value);
              setBranchTouched(true);
            }}
            spellCheck={false}
          />
        </label>
        {!key && (
          <button
            className="primary"
            disabled={!bot.id || !bot.repo || makeKey.isPending}
            onClick={step(async () => setKey((await makeKey.mutateAsync(bot)).result as DeployKey))}
          >
            {makeKey.isPending ? "…" : "Создать ключ"}
          </button>
        )}
        {makeKey.error && <p className="error small">{makeKey.error.message}</p>}
      </div>

      {key && (
        <div className="group form">
          <h2>Ключ в GitHub</h2>
          {key.exists && <p className="warn small">/opt/{bot.id} уже есть и не пуст — код туда не скачается.</p>}
          <pre className="log">{key.public_key}</pre>
          <div className="actions">
            <button onClick={() => void navigator.clipboard.writeText(key.public_key)}>Скопировать</button>
            <a className="button" href={key.settings_url} target="_blank" rel="noreferrer">
              Deploy keys ↗
            </a>
            <button
              className={access?.ok ? undefined : "primary"}
              disabled={check.isPending}
              onClick={step(async () => {
                const a = (await check.mutateAsync(bot)).result as Access;
                setAccess(a);
                if (a.ok && a.default_branch && !branchTouched) setBranch(a.default_branch);
              })}
            >
              {check.isPending ? "…" : "Проверить доступ"}
            </button>
          </div>
          {access && !access.ok && <p className="error small">GitHub не пускает — ключ добавлен, без «Allow write access»?</p>}
          {access?.ok && <p className="muted small">Доступ есть · {key.remote}</p>}
          {check.error && <p className="error small">{check.error.message}</p>}
        </div>
      )}

      {access?.ok && (
        <div className="group form">
          <h2>Код и .env</h2>
          {!code ? (
            <button
              className="primary"
              disabled={clone.isPending}
              onClick={step(async () => {
                const c = (await clone.mutateAsync({ ...bot, branch: branch.trim() })).result as Checkout;
                setCode(c);
                setEnv(c.example || "BOT_TOKEN=\n");
              })}
            >
              {clone.isPending ? "…" : `Скачать в /opt/${bot.id}`}
            </button>
          ) : (
            <>
              <p className={code.compose.length ? "muted small" : "error small"}>
                {code.compose.length
                  ? `${code.dir} · ${code.compose.join(", ")}`
                  : "В корне нет compose.yaml — автодеплой рассчитан на compose-проект"}
                {code.env_exists && <span className="warn"> · .env уже есть, сохранение его заменит</span>}
              </p>
              <textarea
                className="mono"
                value={env}
                onChange={(e) => {
                  setEnv(e.target.value);
                  setEnvSaved(false);
                }}
                rows={Math.min(20, Math.max(6, env.split("\n").length + 1))}
                spellCheck={false}
                aria-label=".env бота"
              />
              <button
                className={envSaved ? undefined : "primary"}
                disabled={saveEnv.isPending}
                onClick={step(async () => {
                  await saveEnv.mutateAsync({ server, id: bot.id, text: env });
                  setEnvSaved(true);
                })}
              >
                {saveEnv.isPending ? "…" : envSaved ? "Сохранено" : "Сохранить .env"}
              </button>
            </>
          )}
          {(clone.error ?? saveEnv.error) && <p className="error small">{(clone.error ?? saveEnv.error)!.message}</p>}
        </div>
      )}

      {envSaved && (
        <div className="group form">
          <h2>Автодеплой</h2>
          {!unit ? (
            <>
              <label>
                Ждать готовности, с
                <input
                  type="number"
                  min={30}
                  max={900}
                  value={timeout}
                  onChange={(e) => setTimeoutS(Number(e.target.value) || 150)}
                />
              </label>
              <button
                className="primary"
                disabled={install.isPending}
                onClick={step(async () => {
                  const r = (await install.mutateAsync({ server, id: bot.id, branch: branch.trim(), health_timeout: timeout }))
                    .result as { unit: string };
                  setUnit(r.unit);
                })}
              >
                {install.isPending ? "…" : "Установить и задеплоить"}
              </button>
            </>
          ) : (
            <>
              <p className="muted small">
                {unit} · раз в минуту деплоит новые коммиты {branch.trim()}, при сбое откатывается ·{" "}
                <Link to={`/orcestr/${server}/${bot.id}`}>сервис</Link>
              </p>
              <DeployLog server={server} unit={unit} />
            </>
          )}
          {install.error && <p className="error small">{install.error.message}</p>}
        </div>
      )}
    </section>
  );
}

function DeployLog({ server, unit }: { server: string; unit: string }) {
  const log = useRead<Line[]>("orcestr.unit_log", { server, unit, tail: 200 }, 3_000);
  const box = useRef<HTMLPreElement>(null);
  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [log.data]);
  return (
    <pre ref={box} className="log">
      {log.error?.message ?? log.data?.map((l) => l.text).join("\n")}
    </pre>
  );
}
