import { useEffect, useState } from "react";

/** Кнопка для заметных действий: первый клик просит второй, через 3 секунды сбрасывается. */
export function ConfirmButton({
  children,
  onConfirm,
  disabled,
}: {
  children: React.ReactNode;
  onConfirm: () => void;
  disabled?: boolean;
}) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 3000);
    return () => clearTimeout(t);
  }, [armed]);

  return (
    <button
      className={armed ? "primary" : undefined}
      disabled={disabled}
      onClick={() => {
        if (armed) {
          setArmed(false);
          onConfirm();
        } else {
          setArmed(true);
        }
      }}
    >
      {armed ? "Точно?" : children}
    </button>
  );
}
