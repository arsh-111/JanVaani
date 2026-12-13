import { LANGS, t, type Lang } from "../lib/i18n";
import { Backdrop } from "./scene/Backdrop";
import { People, PhoneMock } from "./scene/Figure";
import "./scene/scene.css";
import { ThemeToggle } from "./ThemeToggle";

/**
 * Logged-out landing (day / night village design): the village scene behind two people and a phone,
 * the headline, screen-language chips, Log in / Create account and the disclaimer. The scene is decorative and
 * only appears here; the app's other screens use the colour tokens without it.
 * Below 768 px: the scene becomes a short banner above the text; the phone mock and the poles are hidden.
 */
export function Welcome({ lang, setLang, onLogin }: { lang: Lang; setLang: (l: Lang) => void; onLogin: (mode?: "login" | "signup") => void }) {
  return (
    <main className="relative min-h-dvh overflow-hidden bg-bg text-ink md:min-h-screen" data-testid="welcome">
      <div className="flex justify-end px-3 pb-3 pt-[calc(.75rem+env(safe-area-inset-top))] md:absolute md:right-6 md:top-4 md:z-20 md:p-0">
        <ThemeToggle lang={lang} />
      </div>

      <div className="mx-auto grid w-full max-w-6xl md:min-h-screen md:grid-cols-[1.15fr_1fr] md:items-center md:gap-6 md:px-6 md:pb-[14vh]">
        {/* The backdrop fills this banner on phones and the entire welcome screen on desktop. */}
        <div className="relative flex h-[clamp(8rem,28dvh,12rem)] items-end justify-center md:static md:h-auto">
          <Backdrop className="absolute inset-0 h-full w-full" />
          <div className="relative flex h-full items-start md:h-auto md:w-full">
            <People lang={lang} className="h-full w-auto md:mt-[8.4%] md:h-auto md:w-[76.2%]" />
            <PhoneMock lang={lang} className="hidden md:block md:-ml-[9.1%] md:w-[32.9%]" />
          </div>
        </div>

        <div className="relative flex flex-col items-center gap-4 px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-6 text-center md:items-start md:px-0 md:py-16 md:text-left">
          <div className="flex items-center gap-2.5">
            <Mark />
            <span className="jw-serif text-[21px] font-semibold">JanVaani <span className="font-normal">·</span> <span className="font-medium">जनवाणी</span></span>
          </div>
          <div>
            <h1 className="jw-serif text-[clamp(30px,4vw,44px)] font-semibold leading-[1.15]">{t(lang, "welcomeTitle")}</h1>
            <p className="mt-2 text-[17px] text-muted">{t(lang, "welcomeSub")}</p>
          </div>
          <div className="flex flex-wrap justify-center gap-2 md:justify-start" role="radiogroup" aria-label={t(lang, "screenLang")}>
            {LANGS.map((l) => (
              <button key={l.code} type="button" role="radio" aria-checked={lang === l.code} onClick={() => setLang(l.code)} lang={l.code}
                className={`min-h-12 rounded-full border px-5 text-[15px] font-bold transition-colors ${
                  lang === l.code ? "border-transparent bg-primary text-on-primary" : "border-line bg-chip text-chip-ink hover:border-primary-soft"}`}>
                {l.name}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-center gap-3 md:justify-start">
            <button type="button" onClick={() => onLogin("login")} data-testid="welcome-login"
              className="jw-btn jw-primary min-h-[52px] rounded-[14px] px-9 text-[17px]">{t(lang, "login")}</button>
            <button type="button" onClick={() => onLogin("signup")} data-testid="welcome-signup"
              className="jw-btn min-h-[52px] rounded-[14px] border border-line bg-chip px-7 text-[17px] text-chip-ink hover:border-primary-soft">{t(lang, "createAccount")}</button>
          </div>
          <p className="max-w-[400px] text-xs leading-relaxed text-muted">{t(lang, "disclaimer")}</p>
        </div>
      </div>
    </main>
  );
}

export function Mark({ size = 40 }: { size?: number }) {
  return (
    <span className="grid shrink-0 place-items-center rounded-[11px] bg-primary-soft text-white" style={{ width: size, height: size }} aria-hidden="true">
      <svg width={size * 0.55} height={size * 0.55} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
        <rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
      </svg>
    </span>
  );
}
