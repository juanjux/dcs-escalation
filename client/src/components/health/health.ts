import { HealthStatus } from "../../api/liberationApi";

export function hasPersistentDamage(health?: HealthStatus | null): boolean {
  return (
    health?.units.some(
      (unit) =>
        unit.persistent && unit.health_percent > 0 && unit.health_percent < 100,
    ) ?? false
  );
}

// Keep the anchor and viewBox of the original military symbol intact.
export function agentBadgeSvg(svg: string, count = 0): string {
  if (count < 1) return svg;
  const badge =
    '<svg x="57%" y="0" width="43%" height="43%" viewBox="0 0 16 16">' +
    '<circle cx="8" cy="8" r="7.5" fill="#d92e47" stroke="white"/>' +
    '<text x="8" y="12" text-anchor="middle" fill="white" font-family="sans-serif" font-size="11" font-weight="bold">' +
    count +
    "</text></svg>";
  return svg.replace(/<\/svg>$/, badge + "</svg>");
}

export function healthBarSvg(
  svg: string,
  health?: HealthStatus | null,
): string {
  if (!hasPersistentDamage(health)) return svg;
  const fraction = Math.max(
    0,
    Math.min(1, (health?.health_percent ?? 100) / 100),
  );
  // Only milsymbol's rectangular condition bar, never the symbol frame or icon.
  return svg.replace(/<path\b[^>]*(?:\/>|>\s*<\/path>)/g, (path) => {
    const geometry =
      /d="M(-?[\d.]+),(-?[\d.]+) l([\d.]+),0 0,25 -[\d.]+,0 z"/.exec(path);
    if (!geometry || !/fill="rgb\((?:255,255,0|0,255,0)\)"/.test(path))
      return path;
    const [original, x, y, width] = geometry;
    const track = path.replace(/fill="[^"]*"/, 'fill="#35404a"');
    const fill = path
      .replace(
        original,
        `d="M${x},${y} l${Number(width) * fraction},0 0,25 -${Number(width) * fraction},0 z"`,
      )
      .replace(/fill="[^"]*"/, 'fill="rgb(255,140,0)"');
    return track + fill;
  });
}
