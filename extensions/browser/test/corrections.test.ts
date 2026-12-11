// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { discover, type Target } from "../src/discover";
import { apply, stateOf, summary, type Action, type Change } from "../src/fill";

const FORM = `
<form>
  <label for="name">Full name</label><input id="name">
  <label for="city">Current location</label><input id="city" value="Pune">
  <label for="skills">Skills</label><textarea id="skills">I know Python.</textarea>
  <label for="deg">Highest degree</label>
  <select id="deg"><option value="">Select…</option><option value="ba">Bachelor's</option><option value="ma" selected>Master's</option></select>
  <fieldset><legend>Notice period</legend>
    <label><input type="radio" name="np" value="0" checked> Immediate</label><label><input type="radio" name="np" value="30"> 30 days</label></fieldset>
  <fieldset><legend>Languages</legend>
    <label><input type="checkbox" name="l" checked> Marathi</label><label><input type="checkbox" name="l"> Hindi</label></fieldset>
  <label><input type="checkbox" id="relocate" checked> Willing to relocate</label>
</form>`;

const $ = <T extends HTMLElement>(sel: string) => document.querySelector(sel) as T;
const snap = (ts: Target[]) => new Map(ts.map((t) => [t.el, stateOf(t)]));
const id = (ts: Target[], label: string) => ts.find((t) => t.label === label)!.id;
let targets: Target[];
let history: Change[][];
const act = (...actions: Action[]) => apply(targets, actions, history, snap(targets));

beforeEach(() => {
  document.body.innerHTML = FORM;
  targets = discover(document);
  history = [];
});

describe("conversational corrections on the page", () => {
  it("reports which controls are already answered", () => {
    expect(targets.map((t) => [t.label, t.filled])).toEqual([
      ["Full name", false], ["Current location", true], ["Skills", true], ["Highest degree", true],
      ["Notice period", true], ["Languages", true], ["Willing to relocate", true],
    ]);
  });

  it("corrects and replaces answered fields, text and choices alike", () => {
    const o = act(
      { op: "correct", field_id: id(targets, "Current location"), value: "Mumbai" },
      { op: "replace", field_id: id(targets, "Highest degree"), value: "Bachelor's" },
      { op: "correct", field_id: id(targets, "Notice period"), value: "30 days" },
    );
    expect(o.corrected).toBe(3);
    expect($<HTMLInputElement>("#city").value).toBe("Mumbai");
    expect($<HTMLSelectElement>("#deg").value).toBe("ba");
    expect($<HTMLInputElement>("input[value='30']").checked).toBe(true);
    expect(summary(o)).toBe("3 corrected.");
  });

  it("never overwrites an edit the person made while JanVaani was listening", () => {
    const states = snap(targets);
    $<HTMLInputElement>("#city").value = "Delhi"; // typed by hand after the recording started
    const o = apply(targets, [{ op: "correct", field_id: id(targets, "Current location"), value: "Mumbai" }], history, states);
    expect(o.corrected).toBe(0);
    expect(o.skipped).toEqual([id(targets, "Current location")]);
    expect($<HTMLInputElement>("#city").value).toBe("Delhi");
  });

  it("a plain answer never overwrites, even if the server sent one", () => {
    const o = act({ op: "populate", field_id: id(targets, "Current location"), value: "Mumbai" });
    expect(o.populated).toBe(0);
    expect($<HTMLInputElement>("#city").value).toBe("Pune");
  });

  it("appends to text and to checkbox lists, keeping what was there", () => {
    const o = act(
      { op: "append", field_id: id(targets, "Skills"), value: "I have worked with Docker." },
      { op: "append", field_id: id(targets, "Languages"), value: ["Hindi"] },
    );
    expect(o.appended).toBe(2);
    expect($<HTMLTextAreaElement>("#skills").value).toBe("I know Python. I have worked with Docker.");
    expect([...document.querySelectorAll<HTMLInputElement>("input[name=l]")].map((c) => c.checked)).toEqual([true, true]);
  });

  it("clears text, selects, radios, checkbox lists and single checkboxes", () => {
    const o = act(...["Current location", "Highest degree", "Notice period", "Languages", "Willing to relocate"]
      .map((label) => ({ op: "clear" as const, field_id: id(targets, label), value: null })));
    expect(o.cleared).toBe(5);
    expect($<HTMLInputElement>("#city").value).toBe("");
    expect($<HTMLSelectElement>("#deg").value).toBe("");
    expect([...document.querySelectorAll<HTMLInputElement>("input[type=radio]")].some((r) => r.checked)).toBe(false);
    expect([...document.querySelectorAll<HTMLInputElement>("input[name=l]")].some((c) => c.checked)).toBe(false);
    expect($<HTMLInputElement>("#relocate").checked).toBe(false);
  });

  it("undoes the whole last recording, then the one before, and skips fields edited by hand since", () => {
    const first = act({ op: "populate", field_id: id(targets, "Full name"), value: "Ramesh Patil" });
    history.push(first.changes);
    targets = discover(document);
    const second = act(
      { op: "correct", field_id: id(targets, "Current location"), value: "Mumbai" },
      { op: "append", field_id: id(targets, "Skills"), value: "Docker." },
    );
    history.push(second.changes);
    $<HTMLTextAreaElement>("#skills").value = "Edited by me"; // a hand edit after JanVaani's change

    targets = discover(document);
    const undo = act({ op: "undo", field_id: null, value: null });
    expect(undo.undone).toBe(1);
    expect($<HTMLInputElement>("#city").value).toBe("Pune");
    expect($<HTMLTextAreaElement>("#skills").value).toBe("Edited by me");
    expect(summary(undo)).toBe("Last change undone (1 field).");

    targets = discover(document);
    act({ op: "undo", field_id: null, value: null });
    expect($<HTMLInputElement>("#name").value).toBe("");
    expect(summary(act({ op: "undo", field_id: null, value: null }))).toBe("Nothing to undo yet.");
  });

  it("applies undo and a new correction from one recording in order", () => {
    history.push(act({ op: "correct", field_id: id(targets, "Current location"), value: "Mumbai" }).changes);
    targets = discover(document);
    const o = act({ op: "undo", field_id: null, value: null },
      { op: "correct", field_id: id(targets, "Current location"), value: "Nashik" });
    expect(o.undone).toBe(1);
    expect(o.corrected).toBe(1);
    expect($<HTMLInputElement>("#city").value).toBe("Nashik");
    expect(o.changes).toEqual([expect.objectContaining({ before: "Pune", after: "Nashik" })]);
  });
});
