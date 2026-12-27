import L from "leaflet";

import { formatLatitude, formatLongitude, gridPositions, gridStep } from "./grid";
import { textElement } from "./leafletElements";

const GRID_PANE = "coordinate-grid";
/** 介於底圖（200）與資料向量層（400）之間，格線不可蓋住資料 */
const GRID_Z_INDEX = "250";
/** Web Mercator 的可繪製緯度上限 */
const MAX_LATITUDE = 85;

function label(position: L.LatLngExpression, text: string, anchor: L.PointTuple): L.Marker {
  return L.marker(position, {
    icon: L.divIcon({
      html: textElement(text, "map-grid-label"),
      className: "map-grid-anchor",
      iconSize: [0, 0],
      iconAnchor: anchor,
    }),
    interactive: false,
    keyboard: false,
  });
}

/** 畫出目前視野的經緯格線，並隨平移縮放重畫；回傳移除函式 */
export function addCoordinateGrid(map: L.Map): () => void {
  const pane = map.getPane(GRID_PANE) ?? map.createPane(GRID_PANE);
  pane.style.zIndex = GRID_Z_INDEX;
  const group = L.layerGroup().addTo(map);
  const style: L.PolylineOptions = {
    pane: GRID_PANE,
    color: "#7a8a99",
    weight: 1,
    interactive: false,
    className: "map-grid-line",
  };

  const draw = () => {
    group.clearLayers();
    const bounds = map.getBounds();
    const south = Math.max(bounds.getSouth(), -MAX_LATITUDE);
    const north = Math.min(bounds.getNorth(), MAX_LATITUDE);
    const west = bounds.getWest();
    const east = bounds.getEast();
    const step = gridStep(Math.max(north - south, east - west));
    for (const lat of gridPositions(south, north, step)) {
      L.polyline(
        [
          [lat, west],
          [lat, east],
        ],
        style,
      ).addTo(group);
      label([lat, west], formatLatitude(lat), [-4, 8]).addTo(group);
    }
    for (const lon of gridPositions(west, east, step)) {
      L.polyline(
        [
          [south, lon],
          [north, lon],
        ],
        style,
      ).addTo(group);
      label([south, lon], formatLongitude(lon), [-4, 20]).addTo(group);
    }
  };

  draw();
  map.on("moveend", draw);
  return () => {
    map.off("moveend", draw);
    group.remove();
  };
}
