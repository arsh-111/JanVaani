import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";
import { auth } from "../lib/api";
import { MockPanel, type Fixtures } from "./MockPanel";

const examples = {
  mr: ["माझं नाव रमेश पाटील, वय ५४, पुरुष"],
  hi: ["मेरा नाम सीमा पाटिल है, उम्र बावन साल, महिला", "मेरी age 52 years है, mobile number 98765 43210"],
  en: ["My name is Kavita Pawar, age 52, female"],
};
const fixtures: Fixtures = { samples: {}, wrong: {}, demo_script: {}, bursts: examples };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("MockPanel burst samples", () => {
  it.each([
    ["en", "mr", "Several answers in one turn"],
    ["mr", "en", "एकाच वेळी अनेक उत्तरे"],
    ["hi", "hi", "एक बार में कई उत्तर"],
  ] as const)("uses the %s screen label and offers the %s conversation examples", (lang, convLang, label) => {
    const onSay = vi.fn();
    render(<MockPanel fixtures={fixtures} fieldId={null} lang={lang} convLang={convLang}
      onSay={onSay} autoplay={false} setAutoplay={vi.fn()} disabled={false} />);
    expect(screen.getByText(label)).toBeInTheDocument();
    const chips = screen.getAllByTestId("burst-chip");
    expect(chips.map((chip) => chip.textContent?.trim())).toEqual(examples[convLang]);
    expect(screen.queryByTestId("sample-chip")).not.toBeInTheDocument();
    fireEvent.click(chips[chips.length - 1]);
    expect(onSay).toHaveBeenCalledExactlyOnceWith(examples[convLang].at(-1));
  });

  it("still shows regular sample answers when fixtures omit bursts", () => {
    render(<MockPanel fixtures={{ samples: { age: { en: ["52"] } }, wrong: {}, demo_script: {} }}
      fieldId="age" lang="en" convLang="en" onSay={vi.fn()} autoplay={false} setAutoplay={vi.fn()} disabled={false} />);
    expect(screen.getByTestId("sample-chip")).toHaveTextContent("52");
    expect(screen.queryByTestId("burst-chip")).not.toBeInTheDocument();
  });

  it("opens demo tools by default and sends one ordinary utterance with no open question", async () => {
    const sockets: TestSocket[] = [];
    class TestSocket {
      static OPEN = 1;
      readyState = TestSocket.OPEN;
      onopen: (() => void) | null = null;
      onmessage: ((ev: { data: string }) => void) | null = null;
      sent: unknown[] = [];
      constructor() {
        sockets.push(this);
        queueMicrotask(() => this.onopen?.());
      }
      send(data: string) { this.sent.push(JSON.parse(data)); }
      receive(event: object) { this.onmessage?.({ data: JSON.stringify(event) }); }
      close() {}
    }

    const responses: Record<string, unknown> = {
      "/api/health": { tts: { active: "browser" } },
      "/api/mock/fixtures": fixtures,
      "/api/form": { fields: [] },
      "/api/sessions": { record_id: "r1" },
    };
    vi.stubGlobal("WebSocket", TestSocket);
    vi.stubGlobal("fetch", vi.fn(async (url: string) =>
      new Response(JSON.stringify(responses[url]), { headers: { "Content-Type": "application/json" } })));
    auth.save("test-token", { id: 1, username: "asha", role: "asha", full_name: "Demo ASHA", profile: {} });
    localStorage.setItem("JanVaani.lang", "en");
    render(<App />);
    fireEvent.click(screen.getByTestId("start"));
    fireEvent.click(await screen.findByTestId("consent-screening")); // the interviewer card (none here), then the family's consent
    fireEvent.click(screen.getByTestId("consent-agree"));
    await waitFor(() => expect(sockets).toHaveLength(1));
    const socket = sockets[0];
    act(() => {
      socket.receive({ type: "session", mock: true, stt: { active: "mock" } });
      socket.receive({ type: "language", active: "mr", mode: "auto" });
      socket.receive({ type: "awaiting", suggested: null, remaining: [] });
    });
    expect(screen.getByTestId("awaiting")).toBeInTheDocument();
    expect(screen.queryByTestId("current-question")).not.toBeInTheDocument();
    expect(screen.getByTestId("demo-tools-toggle")).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(await screen.findByTestId("burst-chip"));
    expect(socket.sent).toEqual([
      { type: "auth", token: "test-token" },
      { type: "utterance", text: examples.mr[0] },
    ]);
  });
});
