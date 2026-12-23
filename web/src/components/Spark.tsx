/** Линия за период. Шкала всегда 0–100: проценты сравнимы между собой и не «прыгают» от масштаба. */
export function Spark({ values, label }: { values: (number | null)[]; label: string }) {
  const points = values
    .map((v, i) => (v === null ? null : `${i},${100 - Math.min(100, Math.max(0, v))}`))
    .filter(Boolean)
    .join(" ");
  if (!points) return <svg className="spark" aria-hidden />;
  return (
    <svg className="spark" viewBox={`0 0 ${Math.max(1, values.length - 1)} 100`} preserveAspectRatio="none" role="img" aria-label={label}>
      <polyline points={points} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
