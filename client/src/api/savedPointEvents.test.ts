import { handleStreamedEvents } from "./eventstream";
import { replaceAgentMovements } from "./agentMovementsSlice";
import { unculledZonesUpdated } from "./unculledZonesSlice";
import tgosReducer, { deleteTgo, updateTgo } from "./tgosSlice";
import { Tgo } from "./liberationApi";

jest.mock("./gamestate", () => ({ __esModule: true, default: jest.fn() }));

const emptyEvents = {
  updated_flight_positions: {},
  new_combats: [],
  updated_combats: [],
  ended_combats: [],
  navmesh_updates: [],
  updated_unculled_zones: [],
  threat_zones_updated: [],
  new_flights: [],
  updated_flights: [],
  deleted_flights: [],
  selected_flight: null,
  deselected_flight: false,
  updated_front_lines: [],
  deleted_front_lines: [],
  updated_tgos: [],
  updated_control_points: [],
  updated_iads: [],
  deleted_iads: [],
  updated_supply_routes: [],
  reset_on_map_center: null,
  fly_to: null,
  fly_to_zoom: null,
  game_unloaded: false,
  new_turn: false,
};

it("clears agent icons on an empty update and leaves them alone on unrelated events", () => {
  const dispatch = jest.fn();
  handleStreamedEvents(dispatch, { ...emptyEvents, agent_movements: null });
  expect(dispatch).not.toHaveBeenCalled();
  handleStreamedEvents(dispatch, { ...emptyEvents, agent_movements: [] });
  expect(dispatch).toHaveBeenCalledWith(replaceAgentMovements([]));
});

it.each([
  { saved_points_updated: true },
  { deleted_flights: ["flight-1"] },
  { new_turn: true },
  { game_unloaded: true },
])("notifies map pins about relevant streamed changes: %j", (changes) => {
  const listener = jest.fn();
  window.addEventListener("saved-points-changed", listener);
  handleStreamedEvents(jest.fn(), { ...emptyEvents, ...changes });
  expect(listener).toHaveBeenCalledTimes(1);
  expect(listener.mock.calls[0][0].detail).toEqual({
    unloaded: "game_unloaded" in changes,
    reset: "new_turn" in changes,
  });
  window.removeEventListener("saved-points-changed", listener);
});

it("clears cached target circles when the planning overlay becomes hidden", () => {
  const dispatch = jest.fn();
  handleStreamedEvents(dispatch, { ...emptyEvents, unculled_zones_changed: true });
  expect(dispatch).toHaveBeenCalledWith(unculledZonesUpdated([]));
});

it("does not refresh pins on unrelated simulation updates", () => {
  const listener = jest.fn();
  window.addEventListener("saved-points-changed", listener);
  handleStreamedEvents(jest.fn(), emptyEvents);
  expect(listener).not.toHaveBeenCalled();
  window.removeEventListener("saved-points-changed", listener);
});

it("forwards transient button hovers without moving or reloading the map", () => {
  const listener = jest.fn();
  const dispatch = jest.fn();
  const hover = { owner: "button", target_id: "target", position: { lat: 33, lng: 69 } };
  window.addEventListener("map-button-hover", listener);
  handleStreamedEvents(dispatch, { ...emptyEvents, map_hover: hover });
  expect(listener.mock.calls[0][0].detail).toEqual(hover);
  expect(dispatch).not.toHaveBeenCalled();
  window.removeEventListener("map-button-hover", listener);
});

it("deletes absorbed markers after any stale update in the same event", () => {
  const reserve = { id: "reserve" } as Tgo;
  const sam = { id: "sam" } as Tgo;
  const dispatch = jest.fn();
  handleStreamedEvents(dispatch, {
    ...emptyEvents,
    updated_tgos: [reserve],
    deleted_tgos: ["reserve"],
  });
  expect(dispatch).toHaveBeenCalledWith(deleteTgo(["reserve"]));
  const initial = tgosReducer(undefined, updateTgo([reserve, sam]));
  const state = dispatch.mock.calls.reduce(
    (current, [action]) => tgosReducer(current, action),
    initial,
  );
  expect(state.tgos).toEqual({ sam });
});
