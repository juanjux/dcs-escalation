import { ControlPoint } from "../../api/_liberationApi";
import { Icon, IconOptions } from "leaflet";
import ms from "milsymbol";
import { healthBarSvg, symbolIconOptions } from "../health/health";

export class ControlPointIcon extends Icon {
  constructor(
    readonly controlPointId: string,
    options: IconOptions,
  ) {
    super(options);
  }
}

export const iconForControlPoint = (cp: ControlPoint) => {
  const symbol = new ms.Symbol(cp.sidc, {
    size: 24,
    colorMode: "Dark",
  });

  return new ControlPointIcon(
    cp.id,
    symbolIconOptions(
      symbol,
      healthBarSvg(symbol.asSVG(), cp.health),
      cp.agents,
      cp.agent_exposed,
    ),
  );
};
