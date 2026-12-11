import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import Studio from "./studio/Studio";
import "./styles.css";

const root = document.getElementById("root");
if (!root) throw new Error("找不到 #root");
const Replay = lazy(() => import("./studio/ContextComparison").then(m => ({default: m.ContextReplay})));
const params = new URLSearchParams(location.search);
const replay = params.get("contextReplay");

createRoot(root).render(
  <StrictMode>
    {params.get("view") === "runs" ? <App /> : replay
      ? <Suspense fallback={<p role="status">正在加载实测回放…</p>}><Replay label={replay}/></Suspense>
      : <Studio />}
  </StrictMode>,
);
