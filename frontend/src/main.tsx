import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Self-hosted fonts (OFL, bundled by Vite): no request to Google, works offline. unicode-range subsets are only
// downloaded when a page uses those characters; font-display: swap.
import "@fontsource-variable/fraunces/opsz.css";
import "@fontsource-variable/dm-sans/wght.css";
import "@fontsource/noto-sans-devanagari/devanagari-400.css";
import "@fontsource/noto-sans-devanagari/devanagari-600.css";
import "./index.css";
import App from "./App";
import { setupPwa } from "./lib/device";

setupPwa(); // installable app + offline app shell (production builds)

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
