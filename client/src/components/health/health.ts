import { HealthStatus } from "../../api/liberationApi";
import { IconOptions, Point } from "leaflet";
import type { Symbol } from "milsymbol";

export function hasPersistentDamage(health?: HealthStatus | null): boolean {
  return (
    health?.units.some(
      (unit) =>
        unit.persistent && unit.health_percent > 0 && unit.health_percent < 100,
    ) ?? false
  );
}

export function symbolIconOptions(
  symbol: Symbol,
  svg: string,
  agents = 0,
  exposed = false,
): IconOptions {
  const { x, y } = symbol.getAnchor();
  const iconAnchor = new Point(x, y);
  if (exposed || agents > 0) {
    // Milsymbol crops each viewBox to a different origin. Draw the badge in
    // screen pixels outside that viewBox and keep the symbol on its map point.
    const { width, height } = symbol.getSize();
    const pad = exposed ? 11 : 8;
    iconAnchor.y += pad;
    const badge = exposed
      ? `<path d="M0 -11 L11 9 H-11 Z" fill="#ffd43b" stroke="#151b22" stroke-width="2" stroke-linejoin="round"/>
        <path d="M0 -4 V2" stroke="#151b22" stroke-width="3" stroke-linecap="round"/>
        <circle cy="6" r="1.5" fill="#151b22"/>`
      : `<circle r="9" fill="#172333"/>
        <circle r="7.5" fill="#c61b3b" stroke="white" stroke-width="1.5"/>
        <text y="4" text-anchor="middle" fill="white" font-family="Arial, sans-serif" font-size="11" font-weight="bold">${agents}</text>`;
    svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width + pad}" height="${height + pad}">
      <g transform="translate(0 ${pad})">${svg}</g>
      <g transform="translate(${width - 1} ${pad + 1})">${badge}</g>
    </svg>`;
  }
  return {
    iconUrl: "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg),
    iconAnchor,
  };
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
