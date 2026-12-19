/**
 * Theme settings shared by the app and the tiny pre-paint script (/theme-init.js, generated from this file by
 * vite.config.ts). Keep this file free of imports: `bootTheme` is serialised with Function.toString().
 */
export type ThemeMode = "auto" | "day" | "night";
export type ThemeName = "day" | "night";

export const THEME_CONFIG = {
  /** localStorage key for the user's choice ("auto" | "day" | "night"). */
  storageKey: "janvaani.theme",
  /** Auto mode always follows Indian Standard Time, never the device's own time zone. */
  timeZone: "Asia/Kolkata",
  /** Day runs from dayStartHour:00 to nightStartHour:00 (exclusive), IST. 6 and 18 = 06:00 to 17:59. */
  dayStartHour: 6,
  nightStartHour: 18,
  /** Browser UI colour (address bar) per theme. */
  metaColor: { day: "#eef6ff", night: "#071327" },
} as const;

type Config = typeof THEME_CONFIG;

/**
 * Runs before first paint (and is reused by the app): reads the saved mode, resolves auto by the IST hour and
 * sets data-theme / data-theme-mode on <html>. Never throws: storage or Intl problems fall back to auto / day.
 * Self-contained on purpose (no outside references) so it can be inlined as a string.
 */
export function bootTheme(cfg: Config, now: Date = new Date()): { mode: ThemeMode; theme: ThemeName } {
  let mode: ThemeMode = "auto";
  try {
    const saved = window.localStorage.getItem(cfg.storageKey);
    if (saved === "day" || saved === "night" || saved === "auto") mode = saved;
  } catch { /* storage blocked: auto */ }
  let theme: ThemeName = mode === "auto" ? "day" : mode;
  if (mode === "auto") {
    try {
      const hour = Number.parseInt(new Intl.DateTimeFormat("en-IN", { timeZone: cfg.timeZone, hour: "numeric", hour12: false }).format(now), 10) % 24;
      theme = hour >= cfg.dayStartHour && hour < cfg.nightStartHour ? "day" : "night";
    } catch { /* no Intl time zones: day */ }
  }
  try {
    const root = document.documentElement;
    root.setAttribute("data-theme", theme);
    root.setAttribute("data-theme-mode", mode);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", cfg.metaColor[theme]);
  } catch { /* no DOM */ }
  return { mode, theme };
}

/** Source of /theme-init.js. */
export const themeInitScript = () => `(${bootTheme.toString()})(${JSON.stringify(THEME_CONFIG)});\n`;
