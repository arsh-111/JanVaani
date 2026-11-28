import { act, fireEvent, render, screen } from "@testing-library/react";
import { ThemeProvider, AUTO_RECHECK_MS } from "../components/ThemeProvider";
import { ThemeToggle } from "../components/ThemeToggle";
import { getThemeForIST, istHour, readThemeMode } from "./theme";
import { bootTheme, THEME_CONFIG, themeInitScript } from "./themeConfig";

/** IST is UTC+05:30, so hh:mm IST on 28 Nov 2026 is this UTC instant. */
const ist = (hh: number, mm: number) => new Date(Date.UTC(2026, 10, 28, hh, mm) - (5 * 60 + 30) * 60_000);
const html = document.documentElement;
const themeOf = () => html.getAttribute("data-theme");

const mount = () => render(<ThemeProvider><ThemeToggle lang="en" /></ThemeProvider>);

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  try { localStorage.clear(); } catch { /* ignore */ }
  html.removeAttribute("data-theme");
  html.removeAttribute("data-theme-mode");
});

describe("getThemeForIST", () => {
  it.each([
    [5, 59, "night"],
    [6, 0, "day"],
    [17, 59, "day"],
    [18, 0, "night"],
  ])("%i:%i IST is %s", (h, m, expected) => {
    expect(istHour(ist(h, m))).toBe(h);
    expect(getThemeForIST(ist(h, m))).toBe(expected);
  });

  it("uses India time even when the device is in another time zone", () => {
    const before = process.env.TZ;
    process.env.TZ = "America/Los_Angeles"; // UTC-8 in November
    try {
      expect(Intl.DateTimeFormat().resolvedOptions().timeZone).toBe("America/Los_Angeles");
      const at = ist(6, 0); // 06:00 IST = 16:30 the previous evening in Los Angeles
      expect(at.getHours()).toBe(16);
      expect(getThemeForIST(at)).toBe("day");
      expect(getThemeForIST(ist(18, 0))).toBe("night"); // 04:30 in Los Angeles
      expect(getThemeForIST(ist(5, 59))).toBe("night");
    } finally {
      process.env.TZ = before;
    }
  });

  it("the boundary hours are one config constant", () => {
    expect([THEME_CONFIG.dayStartHour, THEME_CONFIG.nightStartHour]).toEqual([6, 18]);
  });
});

describe("pre-paint script", () => {
  it("sets data-theme from storage or the IST hour, the same rules as the app", () => {
    expect(bootTheme(THEME_CONFIG, ist(23, 0))).toEqual({ mode: "auto", theme: "night" });
    expect(themeOf()).toBe("night");
    localStorage.setItem(THEME_CONFIG.storageKey, "day");
    expect(bootTheme(THEME_CONFIG, ist(23, 0))).toEqual({ mode: "day", theme: "day" });
    expect(html.getAttribute("data-theme-mode")).toBe("day");
  });

  it("is a self-contained script", () => {
    localStorage.setItem(THEME_CONFIG.storageKey, "night");
    new Function(themeInitScript())(); // what /theme-init.js runs
    expect(themeOf()).toBe("night");
  });
});

describe("ThemeProvider + ThemeToggle", () => {
  it("auto follows IST and re-checks every minute", () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(ist(17, 59));
    mount();
    expect(themeOf()).toBe("day");
    expect(screen.getByTestId("theme-auto")).toHaveAttribute("aria-pressed", "true");
    act(() => { vi.advanceTimersByTime(AUTO_RECHECK_MS); }); // now 18:00 IST
    expect(themeOf()).toBe("night");
  });

  it("re-checks when the tab becomes visible again", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(ist(5, 59));
    mount();
    expect(themeOf()).toBe("night");
    vi.setSystemTime(ist(6, 0));
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(themeOf()).toBe("day");
  });

  it("a manual choice beats auto", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(ist(22, 0)); // night in IST
    localStorage.setItem("janvaani.theme", "day");
    mount();
    expect(themeOf()).toBe("day");
    expect(screen.getByTestId("theme-day")).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByTestId("theme-auto"));
    expect(themeOf()).toBe("night");
  });

  it("the choice persists across reloads", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(ist(12, 0)); // day in IST
    const first = mount();
    fireEvent.click(screen.getByTestId("theme-night"));
    expect(themeOf()).toBe("night");
    expect(localStorage.getItem("janvaani.theme")).toBe("night");
    first.unmount();
    html.removeAttribute("data-theme"); // a fresh page
    mount();
    expect(readThemeMode()).toBe("night");
    expect(themeOf()).toBe("night");
    expect(screen.getByTestId("theme-night")).toHaveAttribute("aria-pressed", "true");
  });

  it("the toggle is keyboard accessible", () => {
    mount();
    const group = screen.getByRole("group", { name: "Theme" });
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(3);
    for (const b of buttons) {
      expect(group).toContainElement(b);
      expect(b.tagName).toBe("BUTTON"); // native: Tab focuses it, Enter / Space press it
      expect(b).toHaveAttribute("type", "button");
      expect(b).toHaveAttribute("aria-pressed");
      expect(b.getAttribute("aria-label")).toBeTruthy();
      expect(b.tabIndex).toBe(0);
      b.focus();
      expect(document.activeElement).toBe(b);
    }
    expect(screen.getByRole("button", { name: "Dark theme (moon)" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("button", { name: /^Auto · IST/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("does not crash when localStorage throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("blocked", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("blocked", "SecurityError"); });
    expect(readThemeMode()).toBe("auto");
    expect(() => bootTheme(THEME_CONFIG)).not.toThrow();
    mount();
    expect(screen.getByTestId("theme-auto")).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByTestId("theme-night")); // cannot be saved, still applied for this page
    expect(themeOf()).toBe("night");
  });
});
