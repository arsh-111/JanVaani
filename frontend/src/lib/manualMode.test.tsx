import { fireEvent, render, screen } from "@testing-library/react";
import { initialState, reducer, type State } from "./sessionMachine";
import { Conversation } from "../components/Conversation";

const run = (events: any[], s: State = reducer(initialState, { type: "start", recordId: "r1" })) =>
  events.reduce<State>((acc, e) => reducer(acc, { type: "server", event: e }), s);
const q = (field_id: string, source: string) => ({
  type: "question", field_id, section: "personal", text: "तुमचे वय किती पूर्ण वर्षे आहे?", label: "वय", index: 3,
  options: [], field_type: "int", reask: false, source, mode: source === "JanVaani" ? "auto" : "manual",
});

describe("manual (listen) mode", () => {
  it("waits for the ASHA; her question does not become a JanVaani bubble", () => {
    let s = run([{ type: "mode", mode: "manual" }, { type: "awaiting", suggested: { field_id: "name", labels: { en: "Name" } }, remaining: [] }]);
    expect(s.mode).toBe("manual");
    expect(s.question).toBeNull();
    expect(s.awaiting?.suggested?.field_id).toBe("name");
    s = run([
      { type: "final_transcript", transcript_id: 7, text: "तुमचं वय किती?", speaker: "asha", asked_field: "age", confidence: 0.9 },
      q("age", "asha"),
    ], s);
    expect(s.awaiting).toBeNull();
    expect(s.question?.field_id).toBe("age");
    expect(s.messages.map((m) => m.speaker)).toEqual(["asha"]); // no "JanVaani asks" bubble
    expect(s.messages[0]).toMatchObject({ tid: 7, askedField: "age" });
  });

  it("auto mode: JanVaani's own question is a bubble", () => {
    const s = run([q("age", "JanVaani")]);
    expect(s.messages.at(-1)?.speaker).toBe("JanVaani");
  });

  it("silent re-ask becomes an inline hint, not the modal", () => {
    const s = run([q("age", "asha"), { type: "reask", field_id: "age", kind: "reask", silent: true, text: "हे उत्तर योग्य नाही", attempt: 1, max_attempts: 3, options: [] }]);
    expect(s.reask).toBeNull();
    expect(s.hint?.field_id).toBe("age");
    expect(s.phase).not.toBe("reask");
    const s2 = run([{ type: "answer_extracted", field_id: "age", value: 52, display: "52", confidence: 0.9, labels: { en: "Age" } }], s);
    expect(s2.hint).toBeNull();
    expect(s2.messages.at(-1)).toMatchObject({ speaker: "JanVaani", mappedTo: "age" });
  });

  it("relabel and unmapped update the right utterance", () => {
    let s = run([{ type: "final_transcript", transcript_id: 3, text: "पत्ता.", speaker: "family", confidence: 0.9 }]);
    s = reducer(s, { type: "relabel", tid: 3, speaker: "asha" });
    expect(s.messages[0].speaker).toBe("asha");
    s = run([{ type: "final_transcript", transcript_id: 4, text: "नाही", speaker: "family" }, { type: "unmapped", transcript_id: 4 }], s);
    expect(s.messages.at(-1)?.unmapped).toBe(true);
  });

  it("mode survives a reset", () => {
    const s = reducer(reducer(initialState, { type: "setMode", mode: "auto" }), { type: "reset" });
    expect(s.mode).toBe("auto");
  });
});

describe("Conversation in listen mode", () => {
  const s = run([
    { type: "final_transcript", transcript_id: 1, text: "तुमचं वय किती?", speaker: "asha", asked_field: "age", confidence: 0.9 },
    { type: "final_transcript", transcript_id: 2, text: "बावन्न", speaker: "family", mapped_to: "age", confidence: 0.9 },
    { type: "final_transcript", transcript_id: 3, text: "ठीक आहे", speaker: "filler", confidence: 0.9 },
    { type: "final_transcript", transcript_id: 4, text: "नाही", speaker: "family", confidence: 0.9 },
    { type: "unmapped", transcript_id: 4 },
  ]);

  it("shows who spoke, which question was asked and where the answer went; speaker can be flipped", () => {
    const flips: any[] = [];
    render(<Conversation messages={s.messages} partial={null} lang="en" fieldLabels={{ age: { en: "Age" } }}
      onRelabel={(tid, sp) => flips.push([tid, sp])} />);
    expect(screen.getByTestId("asked-chip")).toHaveTextContent("Age");
    expect(screen.getByTestId("mapped-chip")).toHaveTextContent("→ Age");
    expect(screen.getByTestId("unmapped-chip")).toBeInTheDocument();
    expect(screen.getByTestId("filler")).toHaveTextContent("ठीक आहे");
    fireEvent.click(screen.getAllByTestId("speaker-toggle")[1]); // the family answer "बावन्न"
    expect(flips).toEqual([[2, "asha"]]);
  });
});
