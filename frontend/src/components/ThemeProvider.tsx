import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { applyTheme, readThemeMode, resolveTheme, saveThemeMode, type ThemeMode, type ThemeName } from "../lib/theme";

interface ThemeState { mode: ThemeMode; theme: ThemeName; setMode: (m: ThemeMode) => void }

const ThemeContext = createContext<ThemeState | null>(null);

/** How often auto mode re-checks the IST hour. */
export const AUTO_RECHECK_MS = 60_000;
/** Length of the colour cross-fade when the theme changes (matches the CSS transition). */
const SWITCH_MS = 300;

/**
 * Light / dark theme: "auto" follows Indian Standard Time (day 06:00-17:59), "day" and "night" are manual
 * overrides saved in localStorage. Also marks <html data-tab-hidden> so the landing scene pauses when hidden.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>(readThemeMode);
  const [now, setNow] = useState(() => Date.now());
  const theme = resolveTheme(mode, new Date(now));

  // auto: re-check every minute and whenever the tab comes back
  useEffect(() => {
    const onVisible = () => {
      document.documentElement.toggleAttribute("data-tab-hidden", document.hidden);
      if (!document.hidden) setNow(Date.now());
    };
    document.addEventListener("visibilitychange", onVisible);
    const id = mode === "auto" ? window.setInterval(() => setNow(Date.now()), AUTO_RECHECK_MS) : undefined;
    return () => { document.removeEventListener("visibilitychange", onVisible); if (id) window.clearInterval(id); };
  }, [mode]);

  // apply before paint; cross-fade colours only when the theme actually changes (not on first load)
  const applied = useRef<ThemeName | null>(null);
  useLayoutEffect(() => {
    const root = document.documentElement;
    const changed = applied.current !== null && applied.current !== theme;
    if (changed) root.classList.add("jw-theme-switching");
    applyTheme(theme, mode);
    applied.current = theme;
    if (!changed) return;
    const id = window.setTimeout(() => root.classList.remove("jw-theme-switching"), SWITCH_MS + 50);
    return () => window.clearTimeout(id);
  }, [theme, mode]);

  const setMode = useCallback((m: ThemeMode) => { saveThemeMode(m); setModeState(m); setNow(Date.now()); }, []);
  const value = useMemo(() => ({ mode, theme, setMode }), [mode, theme, setMode]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

/** Current theme and a setter. Outside a provider (some unit tests) it reports auto/day and does nothing. */
export function useTheme(): ThemeState {
  return useContext(ThemeContext) ?? FALLBACK;
}
const FALLBACK: ThemeState = { mode: "auto", theme: "day", setMode: () => {} };
