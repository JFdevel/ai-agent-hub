import { useState } from "react";
import { ApiError } from "../api/client";
import { useLogin } from "../api/queries";

export function Login() {
  const login = useLogin();
  const [form, setForm] = useState({ login: "", password: "", code: "" });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  const error =
    login.error instanceof ApiError
      ? login.error.status === 429
        ? "Слишком много попыток"
        : "Неверные данные"
      : login.error
        ? "Нет связи"
        : null;

  return (
    <div className="login">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          login.mutate(form);
        }}
      >
        <input autoFocus autoComplete="username" placeholder="Логин" aria-label="Логин" value={form.login} onChange={set("login")} />
        <input
          type="password"
          autoComplete="current-password"
          placeholder="Пароль"
          aria-label="Пароль"
          value={form.password}
          onChange={set("password")}
        />
        <input
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          placeholder="Код"
          aria-label="Код"
          value={form.code}
          onChange={set("code")}
        />
        <button className="primary" disabled={login.isPending}>
          Войти
        </button>
        {error && <p className="error">{error}</p>}
      </form>
    </div>
  );
}
