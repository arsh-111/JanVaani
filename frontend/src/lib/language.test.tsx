import { render, screen } from "@testing-library/react";
import { initialState, reducer, type State } from "./sessionMachine";
import { Conversation } from "../components/Conversation";

const run = (events: any[], s: State = reducer(initialState, { type: "start", recordId: "r1" })) =>
  events.reduce<State>((acc, e) => reducer(acc, { type: "server", event: e }), s);

describe("conversation language", () => {
  it("tracks the active language and records an auto switch", () => {
    let s = run([{ type: "language", active: "mr", mode: "auto", switched: false }]);
    expect(s.activeLang).toBe("mr");
    expect(s.lastSwitch).toBeNull();
    s = run([{ type: "language", active: "hi", mode: "auto", switched: true, previous: "mr" }], s);
    expect(s.activeLang).toBe("hi");
    expect(s.lastSwitch).toMatchObject({ from: "mr", to: "hi" });
  });

  it("a fixed choice by the ASHA sets mode and language", () => {
    const s = reducer(run([{ type: "language", active: "mr", mode: "auto" }]), { type: "setConvMode", mode: "en" });
    expect(s.convMode).toBe("en");
    expect(s.activeLang).toBe("en");
    expect(reducer(s, { type: "reset" }).convMode).toBe("en"); // remembered for the next interview
  });

  it("keeps detected language tags on family utterances", () => {
    const s = run([{ type: "final_transcript", text: "हाँ, I have cough", speaker: "family", confidence: 0.9,
      lang: "en", lang_tag: "EN+HI", mixed: true }]);
    expect(s.messages.at(-1)).toMatchObject({ langTag: "EN+HI", mixed: true, lang: "en" });
  });
});

describe("Conversation rendering by screen language", () => {
  const s = run([
    { type: "question", field_id: "age", section: "personal", lang: "hi", text: "आपकी उम्र कितने पूरे साल है?",
      texts: { hi: "आपकी उम्र कितने पूरे साल है?", en: "What is your age in completed years?", mr: "तुमचे वय किती पूर्ण वर्षे आहे?" },
      label: "आयु", index: 1, options: [], field_type: "int", reask: false },
    { type: "final_transcript", text: "मेरी age 52 years है", speaker: "family", confidence: 0.95, lang: "hi", lang_tag: "HI+EN", mixed: true },
    { type: "answer_extracted", field_id: "sex", value: "F", display: "महिला", displays: { hi: "महिला", en: "Female", mr: "स्त्री" }, confidence: 0.95, badge: "green" },
  ]);

  it("shows the spoken prompt plus a translation, and extracted values in the screen language", () => {
    render(<Conversation messages={s.messages} partial={null} lang="en" />);
    expect(screen.getByText("आपकी उम्र कितने पूरे साल है?")).toBeInTheDocument();
    expect(screen.getByTestId("translation")).toHaveTextContent("What is your age in completed years?");
    expect(screen.getByText("✓ Female")).toBeInTheDocument();
    expect(screen.getAllByTestId("lang-tag").map((e) => e.textContent)).toContain("HI+EN");
  });

  it("no translation line when screen and conversation language match", () => {
    render(<Conversation messages={s.messages} partial={null} lang="hi" />);
    expect(screen.queryByTestId("translation")).toBeNull();
    expect(screen.getByText("✓ महिला")).toBeInTheDocument();
  });
});
