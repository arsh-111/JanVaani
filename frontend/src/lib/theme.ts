import { THEME_CONFIG, type ThemeMode, type ThemeName } from "./themeConfig";

export type { ThemeMode, ThemeName };

/** The hour (0-23) in India right now, whatever time zone the device is set to. */
export function istHour(now: Date = new Date()): number {
  const h = new Intl.DateTimeFormat("en-IN", { timeZone: THEME_CONFIG.timeZone, hour: "numeric", hour12: false }).format(now);
  return Number.parseInt(h, 10) % 24; // some engines print midnight as "24"
}

/** Day from 06:00 to 17:59 IST, otherwise night (boundaries in THEME_CONFIG). */
export function getThemeForIST(now: Date = new Date()): ThemeName {
  const h = istHour(now);
  return h >= THEME_CONFIG.dayStartHour && h < THEME_CONFIG.nightStartHour ? "day" : "night";
}

export function resolveTheme(mode: ThemeMode, now: Date = new Date()): ThemeName {
  return mode === "auto" ? getThemeForIST(now) : mode;
}

const isMode = (v: unknown): v is ThemeMode => v === "auto" || v === "day" || v === "night";

/** The saved choice; "auto" when nothing is saved or storage is unavailable (private mode, blocked cookies). */
export function readThemeMode(): ThemeMode {
  try {
    const v = window.localStorage.getItem(THEME_CONFIG.storageKey);
    return isMode(v) ? v : "auto";
  } catch {
    return "auto";
  }
}

/** Saves the choice; silently does nothing when storage is unavailable. */
export function saveThemeMode(mode: ThemeMode): void {
  try {
    window.localStorage.setItem(THEME_CONFIG.storageKey, mode);
  } catch { /* the choice then lasts until reload */ }
}

/** Puts the theme on <html> (data-theme drives every colour token) and updates the browser UI colour. */
export function applyTheme(theme: ThemeName, mode: ThemeMode): void {
  const root = document.documentElement;
  root.setAttribute("data-theme", theme);
  root.setAttribute("data-theme-mode", mode);
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_CONFIG.metaColor[theme]);
}
