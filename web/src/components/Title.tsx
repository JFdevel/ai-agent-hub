import { useModules } from "../api/queries";

/** Заголовок раздела модуля. Есть полный интерфейс проекта — рядом ссылка на него. */
export function Title({ module, children }: { module: string; children: React.ReactNode }) {
  const modules = useModules();
  const url = modules.data?.find((m) => m.id === module)?.url;
  return (
    <h1 className="title">
      {children}
      {url && (
        <a className="muted small" href={url} target="_blank" rel="noreferrer">
          ↗
        </a>
      )}
    </h1>
  );
}
