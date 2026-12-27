import L from "leaflet";

/**
 * Leaflet 會把字串內容當成 HTML 解析，而 API 文字來自上傳資料；
 * 一律先建立元素並以 textContent 填入。
 */
export function textElement(text: string, className = ""): HTMLElement {
  const element = document.createElement("span");
  element.className = className;
  element.textContent = text;
  return element;
}

const ICON_SIZE_PX = 20;

/** offset 透過圖示錨點偏移：以像素計，任何縮放層級的間距都相同，標記座標仍是實際位置 */
export function shapeIcon(
  className: string,
  rotationDegrees = 0,
  offset: [number, number] = [0, 0],
): L.DivIcon {
  const shape = textElement("", className);
  if (rotationDegrees !== 0) {
    shape.style.transform = `rotate(${rotationDegrees}deg)`;
  }
  // 指定 className 以取代 Leaflet 預設的白底方框
  return L.divIcon({
    html: shape,
    className: "map-marker",
    iconSize: [ICON_SIZE_PX, ICON_SIZE_PX],
    iconAnchor: [ICON_SIZE_PX / 2 - offset[0], ICON_SIZE_PX / 2 - offset[1]],
  });
}

/** Leaflet 的向量與圖片預設圖示之外，自訂標記需自行支援 Enter／空白鍵啟動 */
export function onActivate(marker: L.Marker, activate: () => void): void {
  marker.on("click", activate);
  marker.on("keydown", (event) => {
    const { originalEvent } = event as L.LeafletKeyboardEvent;
    if (originalEvent.key === "Enter" || originalEvent.key === " ") {
      originalEvent.preventDefault();
      activate();
    }
  });
}
