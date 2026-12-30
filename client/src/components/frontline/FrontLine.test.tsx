import { renderWithProviders } from "../../testutils";
import FrontLine from "./FrontLine";
import { fireEvent } from "@testing-library/react";
import L from "leaflet";
import { MapContainer } from "react-leaflet";

const mockOpenPackage = jest.fn();
jest.mock("../../api/liberationApi", () => ({
  ...jest.requireActual("../../api/liberationApi"),
  useOpenNewFrontLinePackageDialogMutation: () => [mockOpenPackage],
}));

describe("FrontLine", () => {
  it("shows both bases on hover and still opens the package on right-click", () => {
    (L.Browser as any).svg = true;
    const front = {
      id: "front-1",
      blue_cp_name: "Kallax",
      red_cp_name: "Kittila",
      extents: [
        { lat: 0, lng: 0 },
        { lat: 1, lng: 0 },
      ],
    };
    const { container, queryByText } = renderWithProviders(
      <MapContainer center={[0, 0]} zoom={8}>
        <FrontLine front={front} />
      </MapContainer>
    );
    const line = container.querySelector("path.leaflet-interactive")!;
    const label = "Front - Kallax - Kittila";
    expect(queryByText(label)).not.toBeInTheDocument();
    fireEvent.mouseOver(line);
    expect(queryByText(label)).toBeInTheDocument();
    fireEvent.contextMenu(line);
    expect(mockOpenPackage).toHaveBeenCalledWith({ frontLineId: front.id });
    fireEvent.mouseOut(line);
    expect(queryByText(label)).not.toBeInTheDocument();
  });
});
