import ms from "milsymbol";
import { HealthStatus } from "../../api/liberationApi";
import { healthBarSvg, symbolIconOptions } from "./health";

it("keeps the original symbol and anchor when no agents are present", () => {
  const symbol = new ms.Symbol("10032020001213010000", { size: 24 });
  const svg = symbol.asSVG();
  const options = symbolIconOptions(symbol, svg, 0);
  expect(options.iconAnchor).toEqual(symbol.getAnchor());
  expect(decodeURIComponent(options.iconUrl!.split(",")[1])).toBe(svg);
});

it.each([
  ["10032020001213010000", 2],
  ["10061020001301000000", 1],
] as const)("keeps the whole agent badge visible on %s", (sidc, agents) => {
  const symbol = new ms.Symbol(sidc, { size: 24 });
  const svg = symbol.asSVG();
  const options = symbolIconOptions(symbol, svg, agents);
  const doc = new DOMParser().parseFromString(
    decodeURIComponent(options.iconUrl!.split(",")[1]),
    "image/svg+xml",
  );
  const root = doc.documentElement;
  const { width, height } = symbol.getSize();
  const pad = Number(root.getAttribute("height")) - height;
  const { x, y } = symbol.getAnchor();
  expect(options.iconAnchor).toEqual({ x, y: y + pad });
  expect(root.firstElementChild?.getAttribute("transform")).toBe(
    `translate(0 ${pad})`,
  );
  expect(
    root.firstElementChild?.querySelector("svg")?.getAttribute("viewBox"),
  ).toMatch(/^[1-9]\d* [1-9]\d* /);
  const badge = root.lastElementChild!;
  expect(badge.querySelector("text")?.textContent).toBe(String(agents));
  const radius = Number(badge.querySelector("circle")!.getAttribute("r"));
  const [, cx, cy] = /translate\(([\d.]+) ([\d.]+)\)/
    .exec(badge.getAttribute("transform")!)!
    .map(Number);
  expect(cx).toBeCloseTo(width, -1);
  expect(cy - radius).toBeGreaterThanOrEqual(0);
  expect(cx + radius).toBeLessThanOrEqual(Number(root.getAttribute("width")));
});

it.each([0, 1, 2])(
  "prioritizes an exposed agent over the count (%i)",
  (count) => {
    const symbol = new ms.Symbol("10061020001301000000", { size: 24 });
    const options = symbolIconOptions(symbol, symbol.asSVG(), count, true);
    const root = new DOMParser().parseFromString(
      decodeURIComponent(options.iconUrl!.split(",")[1]),
      "image/svg+xml",
    ).documentElement;
    const warning = root.lastElementChild!;
    expect(warning.querySelector('path[fill="#ffd43b"]')).not.toBeNull();
    expect(warning.querySelector("text")).toBeNull();
    const pad = Number(root.getAttribute("height")) - symbol.getSize().height;
    expect(pad).toBeGreaterThanOrEqual(11);
    expect(options.iconAnchor).toEqual({
      x: symbol.getAnchor().x,
      y: symbol.getAnchor().y + pad,
    });
  },
);

const health: HealthStatus = {
  health_percent: 65,
  damage_repaired_per_turn_percent: 30,
  repair_next_turn_percent: 10.5,
  health_next_turn_percent: 75.5,
  units: [
    {
      id: 1,
      name: "Ship",
      health_percent: 65,
      persistent: true,
      damage_repaired_per_turn_percent: 30,
      repair_next_turn_percent: 10.5,
      health_next_turn_percent: 75.5,
    },
  ],
};

it.each(["10031030001201000000", "10033030001201000000"])(
  "draws a proportional orange bar using real milsymbol geometry (%s)",
  (sidc) => {
    const original = new ms.Symbol(sidc, { size: 24 }).asSVG();
    const svg = healthBarSvg(original, health);
    expect(svg).toContain('fill="rgb(255,140,0)"');
    expect(svg).toContain('fill="#35404a"');
    const document = new DOMParser().parseFromString(svg, "image/svg+xml");
    const fill = document.querySelector('path[fill="rgb(255,140,0)"]');
    const track = document.querySelector('path[fill="#35404a"]');
    const width = (path: Element | null) =>
      Number(/ l([\d.]+),0/.exec(path?.getAttribute("d") ?? "")?.[1]);
    expect(width(fill) / width(track)).toBeCloseTo(0.65);
  },
);

it("keeps intact, destroyed and excluded units on their normal bars", () => {
  const original = new ms.Symbol("10031030001201000000", { size: 24 }).asSVG();
  expect(healthBarSvg(original)).toBe(original);
  expect(
    healthBarSvg(original, {
      ...health,
      units: health.units.map((unit) => ({ ...unit, persistent: false })),
    }),
  ).toBe(original);
  expect(
    healthBarSvg(original, {
      ...health,
      units: health.units.map((unit) => ({ ...unit, health_percent: 0 })),
    }),
  ).toBe(original);
});
