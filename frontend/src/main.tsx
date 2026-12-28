import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { isPlatformHost } from "./console/host";
import "./styles.css";

// The console is a separate chunk that only the platform address loads (SRS 19.1, FR-PL1).
const Console = lazy(() => import("./console/Console"));
const onPlatform = isPlatformHost(window.location.hostname);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {onPlatform ? <Suspense fallback={<p>Loading…</p>}><Console /></Suspense> : <App />}
  </StrictMode>,
);
