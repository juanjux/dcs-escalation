import {
  AggregateGroundUnitEntry,
  Tgo as TgoModel,
} from "../../api/liberationApi";
import SplitLines from "../splitlines/SplitLines";
import {
  hasPersistentDamage,
  healthBarSvg,
  symbolIconOptions,
} from "../health/health";
import { Point } from "leaflet";
import TgoIcon from "./TgoIcon";
import ms from "milsymbol";
import { Tooltip } from "react-leaflet";

// milsymbol 3.x paints the operational-condition health bar yellow for "damaged".
// Health-bar contract (server digit in game/theater/theatergroundobject.py):
// green = intact, yellow = damaged, red = all dead unrepaired â€” and ORANGE, done
// here by recolouring the yellow bar, whenever repairs are pending on the dead
// parts (partial or fully-dead alike, per the server's `repairing` flag).
const MILSYMBOL_DAMAGED_YELLOW = "rgb(255,255,0)";
const REPAIRING_ORANGE = "rgb(255,140,0)";

// The health bar says how well the site is working, so what the IADS will do with it
// belongs there: GREY when Skynet will not switch it on at all (no power -- it will not
// see or shoot for the whole mission, and its range rings are not drawn either), VIOLET
// when fighting autonomously, and BLUE during relocation. Moving does not mean that
// a site's independent self-defence weapons cannot engage.
//
// milsymbol paints the bar green when intact and yellow when damaged (the frame colours
// carry spaces inside the rgb(), so these strings only ever match the bar).
const MILSYMBOL_INTACT_GREEN = "rgb(0,255,0)";
const IADS_DARK_GREY = "rgb(130,140,150)";
const IADS_AUTONOMOUS_VIOLET = "rgb(178,120,255)";
export const RELOCATING_BLUE = "rgb(70,160,255)";

export function movementBarColor(tgo: TgoModel): string | null {
  return tgo.category === "armor" &&
    tgo.in_transit === true &&
    tgo.sidc.charAt(6) !== "4"
    ? RELOCATING_BLUE
    : null;
}

export function movementLabel(tgo: TgoModel): string | null {
  if (
    !["armor", "aa", "ewr"].includes(tgo.category) ||
    (!tgo.in_transit && tgo.iads_state !== "relocating")
  ) {
    return null;
  }
  return tgo.blue && tgo.movement_destination_label
    ? `Moving to ${tgo.movement_destination_label}`
    : "Moving";
}

// A destroyed site keeps its red bar. It is dark, of course it is -- but "destroyed" is
// the more useful of the two things to be told, and the red bar is the only place the
// map says it.
export function iadsBarColor(tgo: TgoModel): string | null {
  if (tgo.sidc.charAt(6) === "4") {
    return null;
  }
  if (tgo.iads_state === "dark") {
    return IADS_DARK_GREY;
  }
  if (tgo.iads_state === "relocating") {
    return RELOCATING_BLUE;
  }
  if (tgo.iads_state === "autonomous") {
    return IADS_AUTONOMOUS_VIOLET;
  }
  return null;
}

// APP-6(D) SIDC (see game/sidc.py): the status/condition digit is at index 6.
// "3" == Present/Damaged (the yellow bar). Only a damaged bar gets recoloured:
// a fully-dead unrepaired group carries "4" (red) and stays red.
export function isRepairing(tgo: TgoModel): boolean {
  return tgo.repairing === true && tgo.sidc.charAt(6) === "3";
}

// Entity field of the SIDC, characters 10-15. 150504 is electronic warfare /
// jamming, which milsymbol letters "EW" -- true but not the useful half: what these
// sites jam is GPS, and nothing else on the map does.
const JAMMING_ENTITY = "150504";

export function isJammer(tgo: TgoModel): boolean {
  return tgo.sidc.slice(10, 16) === JAMMING_ENTITY;
}

// milsymbol renders the letters as one <text> and picks the size from the string's
// length at icon-definition time, so a three-letter swap has to carry its own size
// or it overflows the frame.
function relabelAsGps(svg: string): string {
  return svg
    .replace(
      /(<text[^>]*?)font-size="45"([^>]*>)EW<\/text>/,
      '$1font-size="39"$2GPS</text>',
    )
    .replace(/>EW<\/text>/, ">GPS</text>");
}

// APP-6(D) has one symbol for a store of anything, so a factory, a warehouse and a
// fuel depot are the same picture on the map, lettered STOR. Which of the three it is
// happens to be the useful part: a factory is what lets a base recruit ground units,
// and the other two are each worth a different sortie.
//
// milsymbol draws the store as one <path> and the letters as one <text>, so both can
// be swapped for something that says which it is. The frame is 150 wide and the stock
// store fills 60 of it, which leaves the icon small and the letters smaller; these are
// drawn about a fifth larger, up to the room the frame actually has.
const STORE_BUILDING = /d="m 104,75[^"]*"/;
const STORE_LETTERS = /(<text[^>]*?)font-size="23"([^>]*>)STOR<\/text>/;
const STORE_FONT_SIZE = 28;

const STORE_ICONS: Record<string, { label: string; glyph: string }> = {
  // The stock shed with two chimneys, scaled up about its own centre.
  factory: {
    label: "FTRY",
    glyph: "M105,70 H111 V86 H122 V70 H128 V86 H136 V130 H64 V86 H105 Z",
  },
  ware: { label: "WARE", glyph: "M64,78 h72 v52 h-72 z M64,94 h72" },
  fuel: {
    label: "FUEL",
    glyph:
      "M73,84 a27,10 0 0,1 54,0 v42 a27,10 0 0,1 -54,0 z M73,84 a27,10 0 0,0 54,0",
  },
};

export function isStore(tgo: TgoModel): boolean {
  return tgo.category in STORE_ICONS;
}

function relabelStore(svg: string, category: string): string {
  const icon = STORE_ICONS[category];
  if (icon === undefined) {
    return svg;
  }
  // The size is milsymbol's own, picked from the length of the stock letters; the
  // second pass is for a version that picks a different one, where only the letters
  // change and they stay the size they were.
  let out = svg.replace(
    STORE_LETTERS,
    `$1font-size="${STORE_FONT_SIZE}"$2${icon.label}</text>`,
  );
  out = out.replace(/>STOR<\/text>/, `>${icon.label}</text>`);
  return out.replace(STORE_BUILDING, `d="${icon.glyph}"`);
}

export function iconForTgo(tgo: TgoModel) {
  const symbol = new ms.Symbol(tgo.sidc, { size: 24 });
  const repairing = isRepairing(tgo);
  const jammer = isJammer(tgo);
  const store = isStore(tgo);
  const movementColor = movementBarColor(tgo);
  const barColor = movementColor ?? iadsBarColor(tgo);
  const damaged = hasPersistentDamage(tgo.health);
  const agentBadge = tgo.agents || tgo.agent_exposed;
  if (!repairing && !jammer && !store && !barColor && !damaged && !agentBadge) {
    const { x, y } = symbol.getAnchor();
    return new TgoIcon(tgo.id, {
      iconUrl: symbol.toDataURL(),
      iconAnchor: new Point(x, y),
    });
  }
  let svg = healthBarSvg(symbol.asSVG(), tgo.health);
  if (store) {
    svg = relabelStore(svg, tgo.category);
  }
  if (repairing) {
    svg = svg.split(MILSYMBOL_DAMAGED_YELLOW).join(REPAIRING_ORANGE);
  }
  if (barColor && (!damaged || movementColor !== null)) {
    // Movement and IADS state override repair colours without changing bar width.
    for (const was of [
      MILSYMBOL_INTACT_GREEN,
      MILSYMBOL_DAMAGED_YELLOW,
      REPAIRING_ORANGE,
    ]) {
      svg = svg.split(was).join(barColor);
    }
  }
  if (jammer) {
    svg = relabelAsGps(svg);
  }
  return new TgoIcon(
    tgo.id,
    symbolIconOptions(symbol, svg, tgo.agents, tgo.agent_exposed),
  );
}

export function formatInventory(inventory: string[]): string {
  return inventory.length ? inventory.join("\n") : "None";
}

function formatAggregateInventory(
  inventory: AggregateGroundUnitEntry[],
): string {
  return formatInventory(
    inventory.map((entry) => `${entry.count} × ${entry.display_name}`),
  );
}

function InventorySection(props: { label: string; inventory: string }) {
  return (
    <>
      {props.label}:
      {props.inventory === "None" ? (
        <>
          {" None"}
          <br />
        </>
      ) : (
        <>
          <br />
          <SplitLines items={props.inventory.split("\n")} />
        </>
      )}
    </>
  );
}

export function TgoTooltipContent(props: { tgo: TgoModel }) {
  if (props.tgo.inventory_hidden) {
    return (
      <>
        {`${props.tgo.name} (${props.tgo.control_point_name})`}
        <br />
        Inventory unknown
      </>
    );
  }
  const reserve = formatInventory(props.tgo.reserve_units ?? []);
  const expected = formatAggregateInventory(props.tgo.expected_inventory ?? []);
  const unrendered = formatAggregateInventory(
    props.tgo.unrendered_reserve ?? [],
  );
  const transit = formatAggregateInventory(props.tgo.in_transit_units ?? []);
  const units = props.tgo.units;
  const movement = movementLabel(props.tgo);

  return (
    <>
      {`${props.tgo.name} (${props.tgo.control_point_name})`}
      <br />
      {movement && (
        <>
          <b>{movement}</b>
          <br />
        </>
      )}
      {props.tgo.health && hasPersistentDamage(props.tgo.health) && (
        <>
          Health: {props.tgo.health.health_percent}% · next turn:{" "}
          {props.tgo.health.health_next_turn_percent}%
          <br />
        </>
      )}
      {props.tgo.category === "motorpool" ? (
        <>
          <InventorySection label="Motorpool reserve" inventory={reserve} />
          <InventorySection label="Expected next turn" inventory={expected} />
          <InventorySection label="Unrendered reserve" inventory={unrendered} />
          <InventorySection label="In transit" inventory={transit} />
        </>
      ) : (
        <SplitLines items={units} />
      )}
    </>
  );
}

export function TgoTooltip(props: { tgo: TgoModel }) {
  return (
    <Tooltip>
      <TgoTooltipContent tgo={props.tgo} />
      <IadsStateLine tgo={props.tgo} />
    </Tooltip>
  );
}

// What the IADS will do with this site once the mission starts, and why. Only shown
// when it is something other than a site working as designed: saying "networked" on
// every SAM on the map would be noise.
export function IadsStateLine(props: { tgo: TgoModel }) {
  const label = iadsStateLabel(props.tgo);
  if (label == null) {
    return null;
  }
  return (
    <div style={{ marginTop: "0.4em", opacity: 0.85 }}>
      <b>{label}</b>
      {props.tgo.iads_reason ? (
        <div style={{ maxWidth: "36em", whiteSpace: "normal" }}>
          {props.tgo.iads_reason}
        </div>
      ) : null}
    </div>
  );
}

export function iadsStateLabel(tgo: TgoModel): string | null {
  if (tgo.iads_state === "relocating") {
    return "IADS: relocating";
  }
  if (tgo.iads_state === "dark") {
    return tgo.iads_blind ? "IADS: dark, and blind" : "IADS: dark";
  }
  if (tgo.iads_state === "autonomous") {
    return tgo.iads_blind ? "IADS: autonomous, and blind" : "IADS: autonomous";
  }
  if (tgo.iads_blind) {
    return "IADS: no radar of its own";
  }
  return null;
}
