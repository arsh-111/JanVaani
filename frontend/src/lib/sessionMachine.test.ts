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

  it("shows one clean name transcript and confirmation before advancing", () => {
    const start = run([{ type: "session", stt: {} }, q("name"), { type: "partial_transcript", text: "My name is" }]);
    expect(start.partial).toBe("My name is");
    const accepted = run([
      { type: "final_transcript", transcript_id: 1, text: "My name is Kavita Pawar", speaker: "family", mapped_to: "name", confidence: 0.96 },
      { type: "answer_extracted", field_id: "name", value: "Kavita Pawar", display: "Kavita Pawar", confidence: 0.95, badge: "green" },
    ], start);
    expect(accepted.partial).toBeNull();
    expect(accepted.answers).toEqual({ name: "Kavita Pawar" });
    expect(accepted.question?.field_id).toBe("name");
    expect(accepted.pdfVersion).toBe(0);
    const advanced = run([
      { type: "progress", answered: 7, total: 36, remaining: 29, percent: 19 },
      { type: "pdf_updated" }, q("identifier"),
    ], accepted);
    expect(advanced.messages.slice(start.messages.length)).toMatchObject([
      { speaker: "family", text: "My name is Kavita Pawar", mappedTo: "name", final: true },
      { speaker: "JanVaani", text: "✓ Kavita Pawar", mappedTo: "name", badge: "green" },
      { speaker: "JanVaani", text: "Q identifier" },
    ]);
    expect(advanced.progress?.answered).toBe(7);
    expect(advanced.pdfVersion).toBe(1);
    expect(advanced.question?.field_id).toBe("identifier");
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

  it("confirms one typed answer, closes manual entry and moves to the next question", () => {
    const start = run([q("age"), { type: "manual_entry", field_id: "age", text: "type it", question: q("age") }]);
    const accepted = run([
      { type: "answer_extracted", field_id: "age", value: 47, display: "47", confidence: 1, badge: "green", method: "manual" },
    ], start);
    expect(accepted.manual).toBeNull();
    expect(accepted.phase).toBe("listening");
    expect(accepted.answers).toEqual({ age: 47 });
    const advanced = run([
      { type: "progress", answered: 7, total: 36, remaining: 29, percent: 19 },
      { type: "pdf_updated" }, q("health_insurance_scheme"),
    ], accepted);
    expect(advanced.messages.slice(start.messages.length)).toMatchObject([
      { speaker: "JanVaani", text: "✓ 47", mappedTo: "age" },
      { speaker: "JanVaani", text: "Q health_insurance_scheme" },
    ]);
    expect(advanced.question?.field_id).toBe("health_insurance_scheme");
    expect(advanced.pdfVersion).toBe(1);
  });

  it("progress and pdf version update", () => {
    const s = run([{ type: "progress", answered: 12, total: 38, remaining: 26, percent: 32 }, { type: "pdf_updated" }]);
    expect(s.progress).toEqual({ answered: 12, total: 38, remaining: 26, percent: 32 });
    expect(s.pdfVersion).toBe(1);
  });

  it("opens review after a terminal burst with one PDF refresh", () => {
    const done = { type: "done", text: "all done", issues: [], answers: { age: 52, sex: "F" },
      score: { total: 2, items: {}, high_risk: false, actions: [] }, flags: [], warnings: [] };
    const burst = run([{ type: "pdf_updated" }, { ...done, pdf_already_updated: true }]);
    expect(burst.phase).toBe("review");
    expect(burst.answers).toEqual(done.answers);
    expect(burst.pdfVersion).toBe(1);
    expect(run([done]).pdfVersion).toBe(1);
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
