import type { CSSProperties } from "react";

/** Theme colour helpers: every colour is a CSS variable from theme.css (day and night values). */
const F = (v: string, extra: CSSProperties = {}): CSSProperties => ({ fill: `var(--sc-${v})`, ...extra });
const S = (v: string, extra: CSSProperties = {}): CSSProperties => ({ stroke: `var(--sc-${v})`, ...extra });

/** Village backdrop from design/day.html and night.html (1280×680 artboard). Decorative: aria-hidden. */
export function Backdrop({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 1280 680" preserveAspectRatio="xMidYMax slice" className={`jw-scene ${className}`} aria-hidden="true" focusable="false">
      <Sky />
      <SunMoon />
      <Stars />
      <Clouds />
      <path d="M0 470Q180 405 360 452T720 432T1080 442T1280 422V680H0Z" style={F("hill-1")} />
      <TempleAndTrees />
      <path d="M0 545Q300 485 620 535T1280 505V680H0Z" style={F("hill-2")} />
      <path d="M0 615Q400 585 800 608T1280 592V680H0Z" style={F("hill-3")} />
      <Road />
      <Houses />
      <NearTree />
    </svg>
  );
}

function Sky() {
  return (
    <>
      <defs>
        <linearGradient id="sc-sky" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" style={{ stopColor: "var(--sky-top)" }} />
          <stop offset=".55" style={{ stopColor: "var(--sky-mid)" }} />
          <stop offset="1" style={{ stopColor: "var(--sky-bottom)" }} />
        </linearGradient>
      </defs>
      <rect width="1280" height="680" fill="url(#sc-sky)" />
    </>
  );
}

function SunMoon() {
  return (
    <>
      <g className="sc-sun">
        <circle cx="1130" cy="120" r="64" opacity=".6" style={F("sun")} />
        <circle cx="1130" cy="120" r="92" opacity=".25" style={F("sun")} />
      </g>
      <g className="sc-moon">
        <circle cx="1130" cy="120" r="92" opacity=".12" style={F("moon")} />
        <circle cx="1130" cy="120" r="46" style={F("moon")} />
        <circle cx="1118" cy="108" r="8" style={F("crater")} />
        <circle cx="1144" cy="130" r="6" style={F("crater")} />
        <circle cx="1124" cy="136" r="4" style={F("crater")} />
      </g>
    </>
  );
}

const STARS: [number, number, number, number][] = [
  [90, 60, 2, 0], [200, 120, 1.6, 1], [330, 50, 2, 2], [470, 100, 1.6, 0.5], [600, 40, 2, 1.5], [700, 120, 1.6, 2.5], [820, 70, 2, 0.8],
  [930, 40, 1.6, 1.8], [1010, 150, 2, 0.3], [1220, 60, 2, 2.2], [1190, 200, 1.6, 1.2], [140, 190, 1.6, 2.8], [560, 170, 1.6, 0.9], [1080, 40, 1.6, 2],
];
function Stars() {
  return (
    <g className="sc-stars" style={F("star")}>
      {STARS.map(([cx, cy, r, d]) => <circle key={`${cx}-${cy}`} className="sc-star" cx={cx} cy={cy} r={r} style={{ animationDelay: `-${d}s` }} />)}
    </g>
  );
}

function Clouds() {
  return (
    <>
      <g className="sc-drift" style={F("cloud", { opacity: "var(--sc-cloud-op-1)" })}>
        <ellipse cx="0" cy="70" rx="80" ry="20" /><ellipse cx="44" cy="58" rx="44" ry="18" />
      </g>
      <g className="sc-drift" style={F("cloud", { opacity: "var(--sc-cloud-op-2)", animationDuration: "80s", animationDelay: "-40s" })}>
        <ellipse cx="0" cy="150" rx="100" ry="22" />
      </g>
      {/* birds */}
      <g className="sc-drift" fill="none" strokeWidth="1.6" style={S("bird", { opacity: "var(--sc-bird-op)", animationDuration: "26s" })}>
        <path d="M0 40Q6 32 12 40Q18 32 24 40" /><path d="M30 52Q35 45 40 52Q45 45 50 52" />
      </g>
    </>
  );
}

function TempleAndTrees() {
  return (
    <>
      <g style={F("temple")}>
        <rect x="940" y="432" width="56" height="30" />
        <path d="M946 432L968 366L990 432Z" /><path d="M954 402L968 358L982 402Z" />
        <circle cx="968" cy="354" r="4" />
      </g>
      <g style={F("far-tree")}>
        <rect x="877" y="450" width="6" height="16" /><circle cx="880" cy="439" r="16" />
        <rect x="1007" y="454" width="6" height="14" /><circle cx="1010" cy="444" r="14" />
        <rect x="1227" y="444" width="6" height="18" /><circle cx="1230" cy="431" r="18" />
      </g>
    </>
  );
}

const ROAD_LINE = "M650 680Q740 610 840 574T1000 506";
/** [x, y, w, h] of each pole and its cross-arm, nearest first. */
const POLES: [number, number, number, number][] = [
  [724.8, 526, 4.4, 150], [686, 528, 81, 3.1], [812.5, 504, 2.9, 100], [787, 506, 54, 2.1], [885, 496, 2, 64], [869, 498, 35, 2],
  [947, 488, 2, 40], [937, 490, 22, 2], [999, 484, 2, 24], [991, 486, 18, 2],
];
const WIRES = ["M695 529Q744 528 792 507", "M759 529Q798 528 836 507", "M792 507Q832 512 872 499", "M836 507Q868 512 900 499",
  "M872 499Q906 502 939 491", "M900 499Q928 502 957 491", "M939 491Q966 495 993 487", "M957 491Q982 495 1007 487"];

function Road() {
  return (
    <>
      <path d="M600 680Q700 600 820 560T1000 500L1010 505Q860 560 790 610T700 680Z" style={F("road")} />
      <g fill="none" strokeWidth="3" style={S("road-dash", { opacity: "var(--sc-wire-op)" })}>
        <path className="sc-dash" d={ROAD_LINE} strokeDasharray="12 32" />
        <path className="sc-dash sc-dash-b" d={ROAD_LINE} strokeDasharray="12 32" strokeDashoffset="-22" />
      </g>
      {/* poles and wires: hidden on phones */}
      <g className="max-md:hidden">
        <g style={F("pole", { opacity: "var(--sc-pole-op)" })}>
          {POLES.map(([x, y, w, h]) => <rect key={`${x}-${y}`} x={x} y={y} width={w} height={h} />)}
        </g>
        <g fill="none" strokeWidth="1.3" style={S("pole", { opacity: "var(--sc-wire-op)" })}>
          {WIRES.map((d) => <path key={d} d={d} />)}
        </g>
        <path d="M1000 511Q1060 516 1120 512" fill="none" strokeWidth="1" style={S("pole", { opacity: "var(--sc-wire-far-op)" })} />
      </g>
    </>
  );
}

/** One house as drawn in the design: wall, roof with tile lines, eave, posts, door, step, two windows, a potted plant. */
function House({ x, y, w, h, apex, wall, roof, door, win, plantX, plantY }: {
  x: number; y: number; w: number; h: number; apex: number; wall: string; roof: string;
  door: [number, number, number, number]; win: [number, number, number, number][]; plantX: number; plantY: number;
}) {
  const cx = x + w / 2;
  const tiles = [1, 2, 3, 4].map((k) => {
    const yy = y + 2 - ((y + 2 - apex) * k) / 5.2;
    const half = (w / 2 - 2) * (1 - (k - 1) / 4);
    return `M${cx - half} ${yy}L${cx + half} ${yy}`;
  });
  const [dx, dy, dw, dh] = door;
  return (
    <g>
      <ellipse cx={cx} cy={y + h + 2} rx={w * 0.6} ry="5" opacity=".14" style={F("shadow")} />
      <rect x={x} y={y} width={w} height={h} style={F(wall)} />
      <rect x={x} y={y + h - 7} width={w} height="7" opacity=".12" style={F("shade")} />
      <path d={`M${x - 9} ${y + 2}L${cx} ${apex}L${x + w + 9} ${y + 2}Z`} style={F(roof)} />
      {tiles.map((d) => <path key={d} d={d} strokeOpacity=".16" strokeWidth="1.2" style={S("shade")} />)}
      <rect x={x - 9} y={y + 2} width={w + 18} height="4" style={F("trim")} />
      <rect x={x + 5} y={y + 6} width="3" height={h - 13} style={F("wood")} />
      <rect x={x + w - 8} y={y + 6} width="3" height={h - 13} style={F("wood")} />
      <rect x={dx} y={dy} width={dw} height={dh} rx="2" style={F("wood")} />
      <rect x={dx - 3} y={dy + dh} width={dw + 6} height="4" style={F("step")} />
      {win.map(([wx, wy, ww, wh]) => (
        <g key={wx}>
          <rect x={wx} y={wy} width={ww} height={wh} strokeWidth="1.5" style={F("window", { stroke: "var(--sc-trim)" })} />
          <path d={`M${wx + ww / 2} ${wy}v${wh}`} strokeWidth="1" style={S("mullion")} />
        </g>
      ))}
      <rect x={plantX - 6} y={plantY + 6} width="12" height="14" style={F("wall-1")} />
      <circle cx={plantX} cy={plantY} r="6" style={F("leaf-3")} />
    </g>
  );
}

function Houses() {
  return (
    <>
      {/* big house with a smoking chimney */}
      <House x={1042} y={562} w={132} h={72} apex={517} wall="wall-1" roof="roof-1" door={[1095, 592, 26, 35]}
        win={[[1060, 581, 22, 22], [1132, 581, 22, 22]]} plantX={1026} plantY={612} />
      {[[1145, 540, 5, 0], [1150, 528, 7, 1.3], [1155, 516, 9, 2.6]].map(([cx, cy, r, d]) => (
        <circle key={cy} className="sc-smoke" cx={cx} cy={cy} r={r} opacity=".55" style={F("smoke", { animationDelay: `-${d}s` })} />
      ))}
      <rect x="1140" y="528" width="8" height="16" style={F("chimney")} />
      <House x={1198} y={564} w={76} h={50} apex={538} wall="wall-2" roof="roof-2" door={[1228, 585, 15, 22]}
        win={[[1209, 577, 13, 15], [1250, 577, 13, 15]]} plantX={1182} plantY={592} />
      <House x={962} y={532} w={44} h={30} apex={517} wall="wall-3" roof="roof-3" door={[980, 545, 9, 10]}
        win={[[968, 540, 7, 9], [992, 540, 7, 9]]} plantX={946} plantY={540} />
    </>
  );
}

function NearTree() {
  return (
    <g>
      <rect x="1016" y="618" width="6" height="20" style={F("wood")} />
      <circle cx="1019" cy="604" r="20" style={F("leaf-1")} />
      <circle cx="1008" cy="612" r="13" style={F("leaf-2")} />
      <circle cx="1030" cy="610" r="14" style={F("leaf-3")} />
    </g>
  );
}
