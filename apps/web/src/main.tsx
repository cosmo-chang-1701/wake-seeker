import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";

const container = document.getElementById("root");
if (container === null) {
  throw new Error("找不到掛載節點 #root");
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
