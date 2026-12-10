import { fireEvent, render, screen, within } from "@testing-library/react";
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

  it("shows one mapped chip and one confirmation for a volunteered answer", () => {
    const waiting = run([
      { type: "mode", mode: "manual" }, { type: "awaiting", remaining: [] },
      { type: "final_transcript", transcript_id: 1, text: "मी स्त्री आहे", speaker: "family", mapped_to: "sex", volunteered: true },
      { type: "answer_extracted", field_id: "sex", value: "F", display: "Female", confidence: 0.96, badge: "green" },
      { type: "progress", answered: 7, total: 42, remaining: 35, percent: 17 },
      { type: "pdf_updated" }, { type: "awaiting", remaining: [] },
    ]);
    expect(waiting.messages).toMatchObject([
      { speaker: "family", mappedTo: "sex", volunteered: true },
      { speaker: "JanVaani", text: "✓ Female", mappedTo: "sex" },
    ]);
    expect(waiting.answers).toEqual({ sex: "F" });
    expect(waiting.question).toBeNull();
    expect(waiting.awaiting).toBeTruthy();
    expect(waiting.pdfVersion).toBe(1);
    render(<Conversation messages={waiting.messages} partial={null} lang="en" fieldLabels={{ sex: { en: "Sex" } }} />);
    expect(screen.getAllByTestId("mapped-chip")).toHaveLength(1);
    expect(screen.getByTestId("mapped-chip")).toHaveTextContent("→ Sex");
  });

  it("shows only accepted burst fields in one family bubble and localizes them as the screen language changes", () => {
    const messages = run([
      { type: "final_transcript", transcript_id: 8, text: "Age 140, female, waist 88 cm", speaker: "family",
        burst: true, mapped_to: "age", mapped_fields: ["sex", "a4_waist"] },
      { type: "answer_extracted", field_id: "sex", value: "F", display: "Female", burst: true },
      { type: "answer_extracted", field_id: "a4_waist", value: 88, display: "88 cm", burst: true },
    ]).messages;
    const fieldLabels = {
      age: { en: "Age", mr: "वय", hi: "उम्र" },
      sex: { en: "Sex", mr: "लिंग", hi: "लिंग" },
      a4_waist: { en: "Waist", mr: "कंबर", hi: "कमर" },
    };
    const onRelabel = vi.fn();
    const { rerender } = render(<Conversation messages={messages} partial={null} lang="en" fieldLabels={fieldLabels} onRelabel={onRelabel} />);
    const family = screen.getByTestId("msg-family");
    const chips = () => within(family).getAllByTestId("mapped-chip").map((chip) => chip.textContent);
    expect(family).toHaveTextContent("Age 140, female, waist 88 cm");
    expect(chips()).toEqual(["→ Sex · volunteered", "→ Waist · volunteered"]);
    expect(screen.getAllByTestId("msg-JanVaani").map((m) => m.textContent)).toEqual([
      "JanVaani✓ Female", "JanVaani✓ 88 cm",
    ]);
    fireEvent.click(within(family).getByTestId("speaker-toggle"));
    expect(onRelabel).toHaveBeenCalledExactlyOnceWith(8, "asha");

    rerender(<Conversation messages={messages} partial={null} lang="mr" fieldLabels={fieldLabels} onRelabel={onRelabel} />);
    expect(chips()[0]).toContain("→ लिंग");
    expect(chips()[1]).toContain("→ कंबर");
    rerender(<Conversation messages={messages} partial={null} lang="hi" fieldLabels={fieldLabels} onRelabel={onRelabel} />);
    expect(chips()[1]).toContain("→ कमर");
  });

  it("renders no success chip when a burst attempted a pointer and accepted nothing", () => {
    const { messages } = run([
      { type: "final_transcript", transcript_id: 9, text: "age 52, female", speaker: "family", burst: true,
        mapped_to: "age", mapped_fields: [] },
    ]);
    expect(messages[0]).toMatchObject({ burst: true, mappedTo: "age", mappedFields: [] });
    render(<Conversation messages={messages} partial={null} lang="en" fieldLabels={{ age: { en: "Age" } }} />);
    expect(screen.getByTestId("msg-family")).toHaveTextContent("age 52, female");
    expect(screen.queryByTestId("mapped-chip")).not.toBeInTheDocument();
  });
});
