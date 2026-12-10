import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import Studio from "./studio/Studio";
import "./styles.css";

const root = document.getElementById("root");
if (!root) throw new Error("找不到 #root");

createRoot(root).render(
  <StrictMode>
    {new URLSearchParams(location.search).get("view") === "runs" ? <App /> : <Studio />}
  </StrictMode>,
);
