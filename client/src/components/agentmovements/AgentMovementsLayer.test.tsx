import { act } from "@testing-library/react";
import { PropsWithChildren } from "react";
import { gameUnloaded } from "../../api/actions";
import { replaceAgentMovements } from "../../api/agentMovementsSlice";
import { renderWithProviders } from "../../testutils";
import { RELOCATING_BLUE } from "../tgos/shared";
import AgentMovementsLayer from "./AgentMovementsLayer";

jest.mock("react-leaflet", () => ({
  Marker: ({ position, icon, children }: PropsWithChildren<any>) => (
    <div data-testid="jeep" data-position={JSON.stringify(position)}>
      <div dangerouslySetInnerHTML={{ __html: icon.options.html }} />
      {children}
    </div>
  ),
  Tooltip: ({ children }: PropsWithChildren<{}>) => <>{children}</>,
}));

it("shows co-located agents together until their routes diverge", () => {
  const first = {
    id: "1",
    name: "Agent 001",
    position: { lat: 60, lng: 20 },
    destination: "Field",
    remaining_nm: 48.5,
  };
  const second = { ...first, id: "2", name: "Agent 002" };
  const { store, container, getByTestId, queryAllByTestId } = renderWithProviders(
    <AgentMovementsLayer />,
  );
  act(() => {
    store.dispatch(replaceAgentMovements([first, second]));
  });
  const marker = getByTestId("jeep");
  expect(marker.dataset.position).toBe(JSON.stringify(first.position));
  expect(marker.textContent).toContain(first.name);
  expect(marker.textContent).toContain(second.name);
  expect(marker.textContent).toContain("48.5 nm remaining");
  expect(marker.querySelector("svg text")?.textContent).toBe("2");
  expect(marker.querySelector(`rect[fill="${RELOCATING_BLUE}"]`)).toBeTruthy();

  act(() => {
    store.dispatch(
      replaceAgentMovements([first, { ...second, position: { lat: 61, lng: 21 } }]),
    );
  });
  expect(queryAllByTestId("jeep")).toHaveLength(2);
  expect(container.querySelector("svg text")).toBeNull();
  act(() => {
    store.dispatch(gameUnloaded());
  });
  expect(queryAllByTestId("jeep")).toHaveLength(0);
});
