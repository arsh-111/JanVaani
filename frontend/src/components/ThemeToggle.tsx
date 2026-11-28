import { t, type Lang } from "../lib/i18n";
import type { ThemeMode } from "../lib/theme";
import { useTheme } from "./ThemeProvider";

/** Sun / moon / "Auto · IST". Native buttons, so Tab, Enter and Space work; aria-pressed marks the active one. */
export function ThemeToggle({ lang, className = "" }: { lang: Lang; className?: string }) {
  const { mode, setMode } = useTheme();
  const btn = (m: ThemeMode) =>
    `grid min-h-12 min-w-12 place-items-center rounded-full md:min-h-11 md:min-w-11 transition-colors ${
      mode === m ? "bg-primary text-on-primary" : "text-chip-ink hover:bg-soft"}`;
  return (
    <div role="group" aria-label={t(lang, "themeGroup")} data-testid="theme-toggle"
      className={`flex shrink-0 items-center gap-1 rounded-full border border-toggle-line bg-toggle p-1 backdrop-blur ${className}`}>
      <button type="button" className={btn("day")} aria-pressed={mode === "day"} aria-label={t(lang, "themeDay")} title={t(lang, "themeDay")}
        onClick={() => setMode("day")} data-testid="theme-day">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </svg>
      </button>
      <button type="button" className={btn("night")} aria-pressed={mode === "night"} aria-label={t(lang, "themeNight")} title={t(lang, "themeNight")}
        onClick={() => setMode("night")} data-testid="theme-night">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z" />
        </svg>
      </button>
      <button type="button" className={`${btn("auto")} px-3.5 text-[13px] font-bold whitespace-nowrap`} aria-pressed={mode === "auto"}
        aria-label={t(lang, "themeAutoLabel")} title={t(lang, "themeAutoLabel")} onClick={() => setMode("auto")} data-testid="theme-auto">
        {t(lang, "themeAuto")}
      </button>
    </div>
  );
}
