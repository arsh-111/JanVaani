import { initialState, reducer, type State } from "./sessionMachine";

const server = (s: State, event: Record<string, unknown>) => reducer(s, { type: "server", event });

describe("answer_refined (AI clean-up of a free-text answer)", () => {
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
});
