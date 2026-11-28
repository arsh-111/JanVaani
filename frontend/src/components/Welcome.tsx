import { LANGS, t, type Lang } from "../lib/i18n";

/** Logged-out landing: illustration, headline, screen-language chips and one Log in button (opens the existing login modal). */
export function Welcome({ lang, setLang, onLogin }: { lang: Lang; setLang: (l: Lang) => void; onLogin: (mode?: "login" | "signup") => void }) {
  return (
    <main className="jw-fade mx-auto grid min-h-screen w-full max-w-6xl content-center items-center gap-6 px-5 py-8 lg:grid-cols-[1.15fr_1fr] lg:gap-12">
      <div className="mx-auto w-full max-w-[420px] lg:max-w-none"><Illustration lang={lang} /></div>
      <div className="flex flex-col items-center gap-6 text-center lg:items-start lg:text-left">
        <div className="flex items-center gap-2.5">
          <Mark />
          <span className="jw-serif text-[22px] font-bold">Janwani <span className="font-medium text-muted">· जनवाणी</span></span>
        </div>
        <div>
          <h1 className="jw-serif text-[clamp(28px,4.2vw,46px)] font-medium leading-[1.15]">{t(lang, "welcomeTitle")}</h1>
          <p className="mt-2 text-lg text-muted">{t(lang, "welcomeSub")}</p>
        </div>
        <div className="flex flex-wrap justify-center gap-2 lg:justify-start" role="radiogroup" aria-label={t(lang, "screenLang")}>
          {LANGS.map((l) => (
            <button key={l.code} type="button" role="radio" aria-checked={lang === l.code} onClick={() => setLang(l.code)} lang={l.code}
              className={`min-h-11 rounded-full border-[1.5px] px-4 text-sm transition-colors ${lang === l.code ? "border-primary bg-primary text-white" : "border-line bg-transparent text-ink hover:border-primary-soft"}`}>
              {l.name}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center justify-center gap-3 lg:justify-start">
          <button type="button" onClick={() => onLogin("login")} data-testid="welcome-login" className="jw-btn jw-primary min-h-14 rounded-2xl px-12 text-[17px]">{t(lang, "login")}</button>
          <button type="button" onClick={() => onLogin("signup")} data-testid="welcome-signup" className="jw-btn jw-outline min-h-14 rounded-2xl px-6 text-[15px]">{t(lang, "createAccount")}</button>
        </div>
        <p className="max-w-md text-xs text-muted">{t(lang, "disclaimer")}</p>
      </div>
    </main>
  );
}

export function Mark({ size = 40 }: { size?: number }) {
  return (
    <span className="grid shrink-0 place-items-center rounded-[11px] bg-primary-soft text-white" style={{ width: size, height: size }} aria-hidden="true">
      <svg width={size * 0.6} height={size * 0.6} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
        <rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
      </svg>
    </span>
  );
}

/** Two adults facing each other: the family member answering (left, raised hand) and the ASHA asking (right, ID card, tablet). */
/** The family member's clothing keeps its original peach: only the ASHA's terracotta parts follow the theme. */
const MAN_CLOTHING = "#e3a984";

function Illustration({ lang }: { lang: Lang }) {
  const font = "DM Sans Variable, DM Sans, Noto Sans Devanagari, sans-serif";
  return (
    <svg viewBox="0 0 640 380" className="mx-auto block h-auto w-full max-w-[640px]" aria-hidden="true">
      <circle cx="320" cy="250" r="190" fill="var(--soft)" />
      <g transform="rotate(3 190 380)">
        <rect x="174" y="236" width="32" height="44" fill="#b07548" />
        <path d="M60 380C60 292 105 266 190 266S320 292 320 380Z" fill={MAN_CLOTHING} />
        <path d="M163 266L190 300L217 266" fill="none" stroke="var(--ink)" strokeOpacity=".25" strokeWidth="3" />
        <ellipse cx="148" cy="202" rx="6" ry="11" fill="#b9794d" /><ellipse cx="232" cy="202" rx="6" ry="11" fill="#b9794d" />
        <ellipse cx="190" cy="198" rx="42" ry="51" fill="#c68a5e" />
        <path d="M147 192C142 138 238 136 233 192C224 168 160 166 147 192Z" fill="#6e6e6e" />
        <path d="M170 187q9-5 18-1M200 186q9-4 18 1" stroke="#3b2b22" strokeWidth="3" fill="none" strokeLinecap="round" />
        <ellipse cx="180" cy="199" rx="4" ry="2.6" fill="#2a1d17" /><ellipse cx="208" cy="199" rx="4" ry="2.6" fill="#2a1d17" />
        <path d="M195 202q-5 15 2 17" stroke="#8c5a38" strokeWidth="2.5" fill="none" strokeLinecap="round" />
        <path d="M176 226q17-9 34 0q-17 6-34 0Z" fill="#4d4d4d" />
        <path d="M184 236q10 5 20 0" stroke="#6a3d2a" strokeWidth="2.5" fill="none" strokeLinecap="round" />
        <path d="M296 380C306 345 292 326 266 326" stroke={MAN_CLOTHING} strokeWidth="30" fill="none" strokeLinecap="round" />
        <ellipse cx="258" cy="322" rx="15" ry="11" fill="#c68a5e" />
      </g>
      <g transform="rotate(-3 450 380)">
        <rect x="434" y="238" width="32" height="40" fill="#c28a62" />
        <circle cx="502" cy="180" r="21" fill="#1f1a1a" />
        <path d="M330 380C330 292 375 266 450 266S570 292 570 380Z" fill="var(--primary-soft)" />
        <path d="M425 266L450 304L475 266Z" fill="#f3f1ec" />
        <path d="M428 272L446 340M472 272L454 340" stroke="var(--primary-dark)" strokeWidth="4" fill="none" />
        <rect x="436" y="338" width="26" height="32" rx="3" fill="var(--surface)" stroke="var(--line)" strokeWidth="2" />
        <rect x="441" y="344" width="10" height="10" rx="2" fill="var(--primary-soft)" />
        <ellipse cx="450" cy="199" rx="40" ry="49" fill="#d9a077" />
        <path d="M410 196C404 142 496 140 490 196C486 168 424 166 410 196Z" fill="#1f1a1a" />
        <path d="M426 188q9-4 17 0M454 188q8-4 17 0" stroke="#2a1d17" strokeWidth="2.8" fill="none" strokeLinecap="round" />
        <ellipse cx="435" cy="201" rx="4" ry="2.6" fill="#2a1d17" /><ellipse cx="461" cy="201" rx="4" ry="2.6" fill="#2a1d17" />
        <path d="M440 205q-5 13 1 15" stroke="#a8693f" strokeWidth="2.5" fill="none" strokeLinecap="round" />
        <path d="M432 230q11 7 22 0" stroke="#8a4a35" strokeWidth="2.8" fill="none" strokeLinecap="round" />
        <g transform="rotate(-10 505 345)">
          <rect x="458" y="314" width="104" height="74" rx="7" fill="#1b2433" />
          <rect x="464" y="320" width="92" height="62" rx="4" fill="var(--surface)" opacity=".92" />
          <rect x="472" y="330" width="50" height="6" rx="3" fill="var(--primary-soft)" />
          <rect x="472" y="344" width="72" height="5" rx="2.5" fill="var(--line)" />
          <rect x="472" y="356" width="60" height="5" rx="2.5" fill="var(--line)" />
        </g>
        <ellipse cx="466" cy="352" rx="15" ry="9" fill="#d9a077" />
      </g>
      <g className="jw-bubA">
        <path d="M26 18h226a20 20 0 0 1 20 20v34a20 20 0 0 1-20 20h-90l-18 22-6-22H46a20 20 0 0 1-20-20V38a20 20 0 0 1 20-20Z" fill="var(--surface)" stroke="var(--line)" strokeWidth="2" />
        <g className="jw-wave" fill="var(--primary-soft)">
          <rect x="46" y="44" width="5" height="22" rx="2.5" /><rect x="56" y="38" width="5" height="34" rx="2.5" />
          <rect x="66" y="46" width="5" height="18" rx="2.5" /><rect x="76" y="40" width="5" height="30" rx="2.5" />
        </g>
        <text x="98" y="50" fontFamily={font} fontSize="16" fill="var(--ink)" lang={lang}>{t(lang, "bubbleFamily1")}</text>
        <text x="98" y="72" fontFamily={font} fontSize="16" fill="var(--ink)" lang={lang}>{t(lang, "bubbleFamily2")}</text>
      </g>
      <g className="jw-bubB">
        <path d="M380 30h210a20 20 0 0 1 20 20v30a20 20 0 0 1-20 20h-96l-10 24-14-24h-90a20 20 0 0 1-20-20V50a20 20 0 0 1 20-20Z" fill="var(--primary)" />
        <text x="500" y="62" textAnchor="middle" fontFamily={font} fontSize="16" fill="#fff" lang={lang}>{t(lang, "bubbleAsha1")}</text>
        <text x="500" y="84" textAnchor="middle" fontFamily={font} fontSize="13" fill="#fff" opacity=".85" lang={lang}>{t(lang, "bubbleAsha2")}</text>
      </g>
    </svg>
  );
}
