import { initialState, reducer, type State } from "./sessionMachine";

const server = (s: State, event: Record<string, unknown>) => reducer(s, { type: "server", event });

describe("answer_refined (AI clean-up of a free-text answer)", () => {
  it("keeps one messy-name confirmation in place after advancing and refreshes the PDF again", () => {
    const text = "Achha ji listen, my name is Kavita Pawar okay";
    const ruleValue = "Achha Listen Kavita Pawar";
    const progress = { type: "progress", answered: 7, total: 36, remaining: 29, percent: 19 };
    const beforeRefine = [
      { type: "final_transcript", transcript_id: 1, text, speaker: "family", mapped_to: "name" },
      { type: "answer_extracted", field_id: "name", value: ruleValue, display: ruleValue, confidence: 0.72, badge: "amber", method: "rule" },
      progress, { type: "pdf_updated" },
      { type: "question", field_id: "identifier", text: "ID number?", source: "JanVaani" },
    ].reduce(server, initialState);
    expect(beforeRefine.answers.name).toBe(ruleValue);
    expect(beforeRefine.messages).toMatchObject([
      { speaker: "family", text, mappedTo: "name" },
      { speaker: "JanVaani", text: `✓ ${ruleValue}`, mappedTo: "name", badge: "amber" },
      { speaker: "JanVaani", text: "ID number?" },
    ]);
    expect(beforeRefine.pdfVersion).toBe(1);

    const refined = [
      { type: "answer_refined", field_id: "name", value: "Kavita Pawar", display: "Kavita Pawar", confidence: 0.9, badge: "green", method: "ai" },
      progress, { type: "pdf_updated" },
    ].reduce(server, beforeRefine);
    expect(refined.answers).toEqual({ name: "Kavita Pawar" });
    expect(refined.messages).toMatchObject([
      { speaker: "family", text, mappedTo: "name" },
      { speaker: "JanVaani", text: "✓ Kavita Pawar", mappedTo: "name", badge: "green" },
      { speaker: "JanVaani", text: "ID number?" },
    ]);
    expect(refined.question?.field_id).toBe("identifier");
    expect(refined.progress).toEqual(beforeRefine.progress);
    expect(refined.pdfVersion).toBe(2);
  });

  it("replaces the value and updates the line already shown, without adding a new one", () => {
    let s = reducer(initialState, { type: "start", recordId: "r1" });
    s = server(s, { type: "answer_extracted", field_id: "address", value: "I live in Shivapur", display: "I live in Shivapur",
      displays: { en: "I live in Shivapur", hi: "I live in Shivapur", mr: "I live in Shivapur" }, confidence: 0.72, badge: "amber" });
    s = server(s, { type: "answer_extracted", field_id: "age", value: 42, display: "42", confidence: 0.93, badge: "green" });
    const count = s.messages.length;
    s = server(s, { type: "answer_refined", field_id: "address", value: "Shivapur", display: "Shivapur",
      displays: { en: "Shivapur", hi: "Shivapur", mr: "Shivapur" }, confidence: 0.9, badge: "green", method: "ai" });
    expect(s.answers.address).toBe("Shivapur");
    expect(s.messages).toHaveLength(count);
    const line = s.messages.find((m) => m.mappedTo === "address")!;
    expect(line.text).toBe("✓ Shivapur");
    expect(line.texts?.mr).toBe("✓ Shivapur");
    expect(line.badge).toBe("green");
    expect(s.messages.find((m) => m.mappedTo === "age")!.text).toBe("✓ 42"); // other answers untouched
  });

  it("a 'don't know' result clears the value", () => {
    let s = server(initialState, { type: "answer_extracted", field_id: "phc", value: "Maybe the one there", display: "Maybe the one there", confidence: 0.72, badge: "amber" });
    s = server(s, { type: "answer_refined", field_id: "phc", value: null, display: "", confidence: 0.9, badge: "green" });
    expect(s.answers.phc).toBeNull();
    expect(s.messages.at(-1)!.text).toBe("✓ —");
  });

  it("updates the confirmation when a later family burst points to the same field", () => {
    const text = "My name is Kavita Pawar listen, age 52, female";
    const before = [
      { type: "answer_extracted", field_id: "name", value: "Kavita Pawar listen", display: "Kavita Pawar listen", badge: "amber" },
      { type: "final_transcript", speaker: "family", transcript_id: 2, text, burst: true, mapped_to: "name", mapped_fields: ["age", "sex"] },
    ].reduce(server, initialState);
    const after = server(before, { type: "answer_refined", field_id: "name", value: "Kavita Pawar", display: "Kavita Pawar", badge: "green" });
    expect(after.messages.map((m) => m.text)).toEqual(["✓ Kavita Pawar", text]);
    expect(after.messages[1].mappedFields).toEqual(["age", "sex"]);
  });
});
