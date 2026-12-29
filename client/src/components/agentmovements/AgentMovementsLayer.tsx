import { divIcon } from "leaflet";
import { Marker, Tooltip } from "react-leaflet";
import { selectAgentMovements } from "../../api/agentMovementsSlice";
import { AgentMovement } from "../../api/liberationApi";
import { useAppSelector } from "../../app/hooks";
import { RELOCATING_BLUE } from "../tgos/shared";

// Keep the base clickable. The dot marks the actual position and the jeep
// sits just outside the base symbol, even at the start of the first turn.
function jeepIcon(count: number) {
  const badge = count > 1
    ? `<circle cx="34" cy="0" r="9" fill="#192533" stroke="white"/>
       <text x="34" y="4" text-anchor="middle" fill="white" font-size="11" font-weight="bold">${count}</text>`
    : "";
  return divIcon({
    className: "agent-jeep",
    iconSize: [36, 30],
    iconAnchor: [-24, -10],
    tooltipAnchor: [42, 10],
    html: `<svg xmlns="http://www.w3.org/2000/svg" width="36" height="30"
          style="overflow:visible;pointer-events:none">
      <path d="M-24 -10 L2 8" stroke="black" stroke-width="4"/>
      <path d="M-24 -10 L2 8" stroke="${RELOCATING_BLUE}" stroke-width="2"/>
      <circle cx="-24" cy="-10" r="3" fill="${RELOCATING_BLUE}" stroke="black"/>
      <rect x="1" y="1" width="34" height="22" fill="#80e0ff" stroke="black" stroke-width="1.5"/>
      <rect x="1" y="23" width="34" height="6" fill="${RELOCATING_BLUE}" stroke="black" stroke-width="1.5"/>
      <path d="M5 10 H8 L11 5 H22 L26 10 H31 V16 H5 Z" fill="#101d2a"/>
      <path d="M10 10 L12 7 H16 V10 Z M18 7 H21 L23 10 H18 Z" fill="#80e0ff"/>
      <g fill="#101d2a" stroke="#80e0ff">
        <circle cx="11" cy="17" r="3.5"/><circle cx="25" cy="17" r="3.5"/>
      </g>
      ${badge}
    </svg>`,
  });
}

export default function AgentMovementsLayer() {
  const agents = useAppSelector(selectAgentMovements);
  const groups = new Map<string, AgentMovement[]>();
  for (const agent of agents) {
    const key = `${agent.position.lat},${agent.position.lng}`;
    const group = groups.get(key);
    if (group) group.push(agent);
    else groups.set(key, [agent]);
  }
  return (
    <>
      {Array.from(groups, ([key, group]) => (
        <Marker
          key={key}
          position={group[0].position}
          icon={jeepIcon(group.length)}
          zIndexOffset={800}
          alt={group.map((a) => a.name).join(", ")}
        >
          <Tooltip direction="top">
            {group.map((agent) => (
              <div key={agent.id}>
                <strong>{agent.name}</strong> · Jeep
                <br />
                {agent.destination} · {agent.remaining_nm.toFixed(1)} nm remaining
              </div>
            ))}
          </Tooltip>
        </Marker>
      ))}
    </>
  );
}
