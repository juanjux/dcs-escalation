import { createSlice, PayloadAction } from "@reduxjs/toolkit";
import { RootState } from "../app/store";
import { gameLoaded, gameUnloaded } from "./actions";
import { AgentMovement } from "./liberationApi";

const agentMovements = createSlice({
  name: "agentMovements",
  initialState: [] as AgentMovement[],
  reducers: {
    replaceAgentMovements: (_, action: PayloadAction<AgentMovement[]>) =>
      action.payload,
  },
  extraReducers: (builder) => {
    builder.addCase(gameLoaded, (_, action) => action.payload.agent_movements ?? []);
    builder.addCase(gameUnloaded, () => []);
  },
});

export const selectAgentMovements = (state: RootState) => state.agentMovements;
export const { replaceAgentMovements } = agentMovements.actions;
export default agentMovements.reducer;
