import { NavLink, Outlet } from "react-router";
import { useLogout, useMe, useModules, usePending } from "../api/queries";
import { Palette, usePalette } from "./Palette";

export function Layout() {
  const me = useMe();
  const pending = usePending();
  const modules = useModules();
  const logout = useLogout();
  const palette = usePalette();
  const count = pending.data?.length ?? 0;

  return (
    <div className="shell">
      <aside className="sidebar">
        <button className="command" onClick={palette.open}>
          <span>Команда</span>
          <kbd>Ctrl K</kbd>
        </button>
        <nav>
          <NavLink to="/" end>
            Сегодня
            {count > 0 && <span className="badge">{count}</span>}
          </NavLink>
          {modules.data?.map((m) => (
            <NavLink key={m.id} to={`/${m.id}`}>
              {m.title}
            </NavLink>
          ))}
          <NavLink to="/log">Журнал</NavLink>
        </nav>
        <footer>
          <span className="muted">{me.data?.login}</span>
          <button className="link" onClick={() => logout.mutate()}>
            Выйти
          </button>
        </footer>
      </aside>
      <main>
        <Outlet />
      </main>
      {palette.isOpen && <Palette onClose={palette.close} />}
    </div>
  );
}
