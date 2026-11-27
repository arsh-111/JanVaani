import { badgeFor, initialState, progressText, reducer, type State } from "./sessionMachine";

const q = (field_id: string, extra = {}) => ({
  type: "question", field_id, section: "personal", text: `Q ${field_id}`, label: field_id, index: 1, options: [],
  field_type: "text", reask: false, ...extra,
});
const run = (events: any[], start: State = reducer(initialState, { type: "start", recordId: "r1" })) =>
  events.reduce<State>((s, e) => reducer(s, { type: "server", event: e }), start);

describe("session state machine", () => {
  it("connecting -> listening on session event", () => {
    let s = reducer(initialState, { type: "start", recordId: "r1" });
    expect(s.phase).toBe("connecting");
    s = run([{ type: "session", stt: { active: "mock" }, mock: true }], s);
    expect(s.phase).toBe("listening");
    expect(s.sttActive).toBe("mock");
    expect(s.mock).toBe(true);
  });

  it("partial transcript is grey, final becomes a solid message", () => {
    const s1 = run([{ type: "session", stt: {} }, q("name"), { type: "partial_transcript", text: "माझं नाव" }]);
    expect(s1.partial).toBe("माझं नाव");
    const s2 = run([{ type: "final_transcript", text: "माझं नाव सुनीता", speaker: "family", confidence: 0.95 }], s1);
    expect(s2.partial).toBeNull();
    expect(s2.messages.at(-1)).toMatchObject({ speaker: "family", text: "माझं नाव सुनीता", final: true });
  });

  it("validation failure opens re-ask dialog; valid answer for that field closes it", () => {
    let s = run([{ type: "session", stt: {} }, q("age"),
      { type: "validation_failed", field_id: "age", issues: [{ field_id: "age", code: "invalid", message: "bad" }] },
      { type: "reask", field_id: "age", kind: "reask", code: "invalid", text: "again", question: "age?", attempt: 1, max_attempts: 3, options: [], message: "bad" }]);
    expect(s.phase).toBe("reask");
    expect(s.reask?.field_id).toBe("age");
    expect(s.lastIssue?.code).toBe("invalid");
    s = run([{ type: "answer_extracted", field_id: "age", value: 52, display: "52", confidence: 0.93, badge: "green", warnings: [] }], s);
    expect(s.reask).toBeNull();
    expect(s.phase).toBe("listening");
    expect(s.answers.age).toBe(52);
  });

  it("answer for another field does not close the dialog", () => {
    const s = run([{ type: "session", stt: {} },
      { type: "reask", field_id: "age", kind: "reask", text: "again", attempt: 1, max_attempts: 3, options: [] },
      { type: "answer_extracted", field_id: "name", value: "x", display: "x", confidence: 0.9 }]);
    expect(s.reask?.field_id).toBe("age");
  });

  it("manual entry replaces the re-ask, and done opens review", () => {
    let s = run([{ type: "session", stt: {} },
      { type: "reask", field_id: "age", kind: "reask", text: "again", attempt: 3, max_attempts: 3, options: [] },
      { type: "manual_entry", field_id: "age", text: "type it", question: q("age") }]);
    expect(s.phase).toBe("manual");
    expect(s.reask).toBeNull();
    expect(s.manual?.field_id).toBe("age");
    s = run([{ type: "done", text: "all done", issues: [], answers: { age: 47 }, score: { total: 1, items: {}, high_risk: false, actions: [] }, flags: [], warnings: [] }], s);
    expect(s.phase).toBe("review");
    expect(s.manual).toBeNull();
  });

  it("progress and pdf version update", () => {
    const s = run([{ type: "progress", answered: 12, total: 38, remaining: 26, percent: 32 }, { type: "pdf_updated" }]);
    expect(s.progress).toEqual({ answered: 12, total: 38, remaining: 26, percent: 32 });
    expect(s.pdfVersion).toBe(1);
  });

  it("noise and stt fallback banners", () => {
    const s = run([{ type: "noise", text: "Too noisy" }, { type: "stt_error", message: "down", fallback: "browser" }]);
    expect(s.banners.noise).toBe("Too noisy");
    expect(s.sttActive).toBe("browser");
  });

  it("submitted is terminal until reset", () => {
    let s = reducer(run([{ type: "session", stt: {} }]), { type: "submitted" });
    expect(s.phase).toBe("submitted");
    s = reducer(s, { type: "reset" });
    expect(s.phase).toBe("idle");
  });
});

describe("helpers", () => {
  it("progress text", () => {
    expect(progressText({ answered: 12, total: 38, remaining: 26, percent: 32 }, "{answered} of {total} questions answered, {remaining} remaining"))
      .toBe("12 of 38 questions answered, 26 remaining");
  });
  it("confidence badges", () => {
    expect(badgeFor(0.8)).toBe("green");
    expect(badgeFor(0.79)).toBe("amber");
    expect(badgeFor(0.6)).toBe("amber");
    expect(badgeFor(0.59)).toBe("red");
    expect(badgeFor(undefined)).toBe("none");
  });
});
