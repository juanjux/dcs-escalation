import { selectMapCenter, selectMapZoom } from "../../api/mapSlice";
import { useAppSelector } from "../../app/hooks";
import MapLayersControl from "../maplayers/MapLayersControl";
import CoordinatePicker from "../coordinatepicker";
import DrawMode from "../coordinatepicker/DrawMode";
import SavedPointPins from "../savedpointpins/SavedPointPins";
import MapSearch from "../mapsearch";
import MapButtonHover from "../maphover/MapButtonHover";
import LeafletRuler from "../ruler/Ruler";
import GroundDestinationMode from "../grounddestination/GroundDestinationMap";
import "./LiberationMap.css";
import { LatLngTuple, Map } from "leaflet";
import { useCallback, useEffect, useRef, useState } from "react";
import { MapContainer, ScaleControl } from "react-leaflet";

export default function LiberationMap() {
  const map = useRef<Map>(null);
  const mapCenter = useAppSelector(selectMapCenter);
  const wantedZoom = useAppSelector(selectMapZoom);
  const [selecting, setSelecting] = useState(false);
  const [groundDestination, setGroundDestination] = useState<
    boolean | LatLngTuple[][]
  >(false);
  const selectingRef = useRef(false);
  const selectionChanged = useCallback(
    (active: boolean, mode?: "ground" | "missile", mask?: LatLngTuple[][]) => {
      selectingRef.current = active;
      setSelecting(active);
      setGroundDestination(active && mode === "ground" && (mask ?? true));
    },
    [],
  );
  useEffect(() => {
    if (selectingRef.current) return;
    map.current?.setView(mapCenter, wantedZoom ?? map.current?.getZoom() ?? 8, {
      animate: true,
      duration: 1,
    });
  }, [mapCenter, wantedZoom]);
  return (
    <MapContainer
      // Vector layers need a ready view before their mount effects run.
      center={mapCenter}
      zoom={map.current?.getZoom() ?? 8}
      zoomControl={false}
      ref={map}
    >
      <ScaleControl />
      <MapButtonHover />
      <MapLayersControl groundDestination={groundDestination} />
      {!selecting && <LeafletRuler />}
      {!selecting && <MapSearch />}
      {!selecting && <CoordinatePicker />}
      {!selecting && <DrawMode />}
      {!selecting && <SavedPointPins />}
      <GroundDestinationMode onActiveChange={selectionChanged} />
    </MapContainer>
  );
}
