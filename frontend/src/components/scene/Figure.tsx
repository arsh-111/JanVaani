import type { CSSProperties } from "react";
import { t, type Lang } from "../../lib/i18n";

const F = (v: string, extra: CSSProperties = {}): CSSProperties => ({ fill: `var(--${v})`, ...extra });
const sans: CSSProperties = { fontFamily: "var(--font-sans)" };
const deva: CSSProperties = { fontFamily: "var(--font-deva)" };

/**
 * The family member (left) and the ASHA (right) with speech bubbles, on the pale blob and circle. Same artboard
 * artboard coordinates as the backdrop; the viewBox crops to this part. Decorative: aria-hidden. Text from i18n.
 */
export function People({ lang, className = "" }: { lang: Lang; className?: string }) {
  return (
    <svg viewBox="20 245 545 420" className={`jw-scene ${className}`} aria-hidden="true" focusable="false">
      <path d="M70 600C20 470 40 330 150 290C250 250 400 250 470 330C560 430 520 570 400 610C300 640 120 660 70 600Z" style={F("fig-blob")} />
      <ellipse cx="260" cy="596" rx="230" ry="12" opacity=".12" style={F("sc-shadow")} />
      <g transform="translate(70 262) scale(1.1)">
        {/* the circle ends where the two people stand (the design's artboard edge did this) */}
        <clipPath id="fig-ground"><rect x="-20" y="0" width="400" height="300" /></clipPath>
        <circle cx="168" cy="262" r="152" clipPath="url(#fig-ground)" style={F("sc-circle")} />
        {/* family member's bubble */}
        <rect x="0" y="68" width="165" height="52" rx="14" strokeWidth="1.5" style={F("fig-bubble", { stroke: "var(--fig-bubble-line)" })} />
        <path d="M40 120L52 136L64 120Z" style={F("fig-bubble")} />
        <g style={F("fig-wave")}>
          <rect x="16" y="86" width="4" height="22" rx="2" /><rect x="24" y="80" width="4" height="34" rx="2" /><rect x="32" y="90" width="4" height="14" rx="2" />
        </g>
        <text x="46" y="92" fontSize="14" lang={lang} style={F("fig-bubble-ink", sans)}>{t(lang, "bubbleFamily1")}</text>
        <text x="46" y="110" fontSize="14" lang={lang} style={F("fig-bubble-ink", sans)}>{t(lang, "bubbleFamily2")}</text>
        {/* ASHA's bubble */}
        <rect x="170" y="14" width="162" height="56" rx="14" style={F("fig-ask")} />
        <path d="M250 70L262 86L274 70Z" style={F("fig-ask")} />
        <text x="184" y="38" fontSize="14" fontWeight="700" lang={lang} style={F("fig-ask-ink", sans)}>{t(lang, "bubbleAsha1")}</text>
        <text x="184" y="57" fontSize="12" lang={lang} style={F("fig-ask-ink", sans)}>{t(lang, "bubbleAsha2")}</text>
        {/* family member */}
        <path d="M0 300Q8 222 66 212L112 212Q160 222 168 300Z" style={F("fig-man-top")} />
        <path d="M62 214L84 244L106 214" fill="none" strokeWidth="3" style={{ stroke: "var(--fig-man-collar)" }} />
        <ellipse cx="118" cy="268" rx="12" ry="9" style={F("fig-man-hand")} />
        <circle cx="84" cy="168" r="34" style={F("fig-man-skin")} />
        <path d="M50 160Q52 128 84 128Q116 128 118 160Q84 146 50 160Z" style={F("fig-man-hair")} />
        <circle cx="72" cy="170" r="2.5" style={F("fig-eye")} /><circle cx="96" cy="170" r="2.5" style={F("fig-eye")} />
        <path d="M70 188Q84 182 98 188Q84 194 70 188Z" style={F("fig-mustache")} />
        {/* ASHA with ID card and tablet */}
        <path d="M176 300Q184 224 240 214L292 214Q336 224 336 300Z" style={F("fig-asha-top")} />
        <path d="M222 214L250 246L280 214Z" style={F("fig-asha-collar")} />
        <circle cx="258" cy="170" r="32" style={F("fig-asha-skin")} />
        <path d="M226 166Q228 134 258 134Q290 134 292 166Q258 150 226 166Z" style={F("fig-asha-hair")} />
        <circle cx="296" cy="140" r="17" style={F("fig-asha-hair")} />
        <circle cx="247" cy="172" r="2.5" style={F("fig-eye")} /><circle cx="269" cy="172" r="2.5" style={F("fig-eye")} />
        <path d="M247 186Q258 194 270 186" fill="none" strokeWidth="2.5" style={{ stroke: "var(--fig-eye)" }} />
        <rect x="206" y="270" width="26" height="30" rx="3" style={F("fig-card")} />
        <g transform="rotate(-18 280 280)">
          <rect x="236" y="252" width="100" height="64" rx="6" style={F("fig-tablet")} />
          <rect x="242" y="258" width="88" height="52" rx="3" style={F("fig-tablet-screen")} />
          <rect x="250" y="270" width="50" height="6" rx="3" style={F("fig-tablet-bar-1")} />
          <rect x="250" y="284" width="64" height="6" rx="3" style={F("fig-tablet-bar-2")} />
        </g>
      </g>
    </svg>
  );
}

const BARS = [16, 30, 44, 26, 40, 22, 36, 18, 32, 46, 28];

/** Static phone showing one question being answered. Hidden on phones. Text from i18n (mr / hi / en). */
export function PhoneMock({ lang, className = "" }: { lang: Lang; className?: string }) {
  return (
    <svg viewBox="480 185 235 420" className={`jw-scene ${className}`} aria-hidden="true" focusable="false">
      <g transform="rotate(-3 595 390)">
        <rect x="506" y="210" width="190" height="380" rx="30" opacity=".18" style={F("ph-frame")} />
        <rect x="500" y="200" width="190" height="380" rx="30" style={F("ph-frame")} />
        <rect x="508" y="208" width="174" height="364" rx="24" style={F("ph-screen")} />
        <text x="522" y="240" fontSize="11" lang={lang} style={F("ph-muted", sans)}>{t(lang, "phoneProgress")}</text>
        <rect x="522" y="248" width="146" height="5" rx="2.5" style={F("ph-track")} />
        <rect x="522" y="248" width="50" height="5" rx="2.5" style={F("ph-accent")} />
        <text x="522" y="286" fontSize="19" fontWeight="700" lang={lang} style={F("ph-ink", deva)}>{t(lang, "phoneQ1")}</text>
        <text x="522" y="312" fontSize="19" fontWeight="700" lang={lang} style={F("ph-ink", deva)}>{t(lang, "phoneQ2")}</text>
        <rect x="518" y="330" width="154" height="66" rx="12" style={F("ph-box")} />
        <text x="528" y="351" fontSize="11" lang={lang} style={F("ph-muted", sans)}>{t(lang, "phoneHeard1")}</text>
        <text x="528" y="368" fontSize="11" lang={lang} style={F("ph-muted", sans)}>{t(lang, "phoneHeard2")}</text>
        <rect x="528" y="374" width="92" height="16" rx="8" style={F("ph-chip")} />
        <text x="574" y="386" fontSize="10" fontWeight="700" textAnchor="middle" lang={lang} style={F("ph-chip-ink", sans)}>{t(lang, "phoneChip")}</text>
        <rect x="518" y="408" width="72" height="34" rx="17" style={F("ph-accent")} />
        <text x="554" y="430" fontSize="12" fontWeight="700" textAnchor="middle" lang={lang} style={F("ph-accent-ink", sans)}>{t(lang, "phoneConfirm")}</text>
        <rect x="598" y="408" width="72" height="34" rx="17" fill="none" strokeWidth="1.5" style={{ stroke: "var(--ph-line)" }} />
        <text x="634" y="430" fontSize="12" fontWeight="700" textAnchor="middle" lang={lang} style={F("ph-accent", sans)}>{t(lang, "phoneEdit")}</text>
        <g style={F("ph-wave")}>
          {BARS.map((h, i) => (
            <rect key={i} className="sc-wave" x={536 + i * 10} y={476 - h / 2} width="4" height={h} rx="2" style={{ animationDelay: `-${(i * 0.13).toFixed(2)}s` }} />
          ))}
        </g>
        <circle cx="595" cy="530" r="20" style={F("ph-accent")} />
        <circle className="sc-ring" cx="595" cy="530" r="20" opacity=".4" style={F("ph-accent")} />
      </g>
    </svg>
  );
}
