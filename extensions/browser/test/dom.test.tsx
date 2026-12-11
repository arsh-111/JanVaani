// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { discover, schema, signature } from "../src/discover";
import { apply, stateOf, type Action } from "../src/fill";
import type { Target } from "../src/discover";

/** Plain answers (op populate) against the state the page has right now. */
function fillAll(targets: Target[], results: Omit<Action, "op">[]) {
  const o = apply(targets, results.map((r) => ({ op: "populate" as const, ...r })), [], new Map(targets.map((t) => [t.el, stateOf(t)])));
  return { filled: o.populated, skipped: o.skipped };
}

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const HIRING = `
<form id="apply">
  <label for="name">Full name *</label><input id="name" name="name" required>
  <label>Email <input id="email" type="email"></label>
  <input id="phone" type="tel" placeholder="Phone number">
  <label for="exp">Years of experience</label><input id="exp" type="number" min="0" max="60">
  <label for="dob">Date of birth</label><input id="dob" type="date">
  <label for="why">Why do you want to work with us?</label><textarea id="why" maxlength="2000"></textarea>
  <label for="deg">Highest degree</label>
  <select id="deg"><option value="">Select…</option><option value="ba">Bachelor's</option><option value="ma">Master's</option></select>
  <fieldset><legend>Gender</legend>
    <label><input type="radio" name="g" value="m"> Male</label><label><input type="radio" name="g" value="f"> Female</label>
  </fieldset>
  <fieldset><legend>Languages you speak</legend>
    <label><input type="checkbox" name="l" value="mr"> Marathi</label><label><input type="checkbox" name="l" value="hi"> Hindi</label>
    <label><input type="checkbox" name="l" value="en"> English</label>
  </fieldset>
  <label><input type="checkbox" id="relocate"> I am willing to relocate</label>
  <label for="city">Current city</label><input id="city" value="Pune">
  <label for="pw">Password</label><input id="pw" type="password">
  <label for="otp">Enter code</label><input id="otp" autocomplete="one-time-code">
  <label for="card">Card number</label><input id="card">
  <label for="aad">Aadhaar number</label><input id="aad">
  <div class="g-recaptcha"><input id="cap" aria-label="Type the characters"></div>
  <label for="ro">Reference id</label><input id="ro" readonly>
  <label for="dis">Disabled</label><input id="dis" disabled>
  <input type="hidden" name="csrf" value="x">
  <div style="display:none"><label for="hid">Hidden question</label><input id="hid"></div>
  <button type="submit">Submit application</button>
</form>`;

const $ = <T extends HTMLElement>(sel: string) => document.querySelector(sel) as T;

describe("standard HTML form", () => {
  beforeEach(() => { document.body.innerHTML = HIRING; });

  it("finds each question with its label, flags answered ones, and skips sensitive, hidden, disabled and read-only ones", () => {
    const found = discover(document);
    expect(found.map((t) => [t.kind, t.label])).toEqual([
      ["text", "Full name"], ["email", "Email"], ["tel", "Phone number"], ["number", "Years of experience"],
      ["date", "Date of birth"], ["textarea", "Why do you want to work with us?"], ["select", "Highest degree"],
      ["text", "Current city"], ["radio", "Gender"], ["checkbox_group", "Languages you speak"], ["checkbox", "I am willing to relocate"],
    ]);
    const sent = schema(found);
    expect(sent[0]).toEqual({ id: "f0", type: "text", label: "Full name", options: [], required: true });
    expect(sent[3]).toMatchObject({ min: 0, max: 60 });
    expect(sent[5]).toMatchObject({ maxlength: 2000 });
    expect(sent[6].options).toEqual(["Bachelor's", "Master's"]);
    expect(sent[7]).toEqual({ id: "f7", type: "text", label: "Current city", options: [], required: false, filled: true });
    expect(sent.filter((f) => "filled" in f)).toHaveLength(1);
    expect(JSON.stringify(sent)).not.toMatch(/Pune|csrf|Password|code|Card|Aadhaar|characters/);
  });

  it("fills every control directly, fires input/change, verifies, and never submits", () => {
    const targets = discover(document);
    const submit = vi.fn((e: Event) => e.preventDefault());
    $("form").addEventListener("submit", submit);
    const changes: string[] = [];
    document.addEventListener("change", (e) => changes.push((e.target as HTMLElement).id || (e.target as HTMLInputElement).value));
    const { filled, skipped } = fillAll(targets, [
      { field_id: "f0", value: "Priya Shah" }, { field_id: "f1", value: "priya@example.com" },
      { field_id: "f2", value: "9876543210" }, { field_id: "f3", value: "6" }, { field_id: "f4", value: "1990-03-07" },
      { field_id: "f5", value: "I love building tools for health workers." }, { field_id: "f6", value: "Master's" },
      { field_id: "f7", value: "Mumbai" }, // answered already: a plain answer never overwrites it
      { field_id: "f8", value: "Female" }, { field_id: "f9", value: ["Marathi", "English"] }, { field_id: "f10", value: true },
      { field_id: "f99", value: "not a field" },
    ]);
    expect(filled).toBe(10);
    expect(skipped).toEqual(["f7", "f99"]);
    expect($<HTMLInputElement>("#name").value).toBe("Priya Shah");
    expect($<HTMLInputElement>("#dob").value).toBe("1990-03-07");
    expect($<HTMLTextAreaElement>("#why").value).toBe("I love building tools for health workers.");
    expect($<HTMLSelectElement>("#deg").value).toBe("ma");
    expect($<HTMLInputElement>("input[value=f]").checked).toBe(true);
    expect([...document.querySelectorAll<HTMLInputElement>("input[name=l]")].map((c) => c.checked)).toEqual([true, false, true]);
    expect($<HTMLInputElement>("#relocate").checked).toBe(true);
    expect($<HTMLInputElement>("#city").value).toBe("Pune");
    expect(changes).toContain("name");
    expect(submit).not.toHaveBeenCalled();
  });

  it("leaves a field alone when the person typed in it meanwhile, and rejects answers that are not an option", () => {
    const targets = discover(document);
    $<HTMLInputElement>("#name").value = "Typed by me";
    const { filled, skipped } = fillAll(targets, [
      { field_id: "f0", value: "Priya Shah" }, { field_id: "f6", value: "PhD" }, { field_id: "f8", value: "Other" },
      { field_id: "f10", value: false },
    ]);
    expect(filled).toBe(0);
    expect(skipped).toEqual(["f0", "f6", "f8", "f10"]);
    expect($<HTMLInputElement>("#name").value).toBe("Typed by me");
    expect($<HTMLSelectElement>("#deg").value).toBe("");
  });

  it("gives a different signature when the form changes, so stale answers are not applied", () => {
    const before = signature(discover(document));
    $("#exp").remove();
    expect(signature(discover(document))).not.toBe(before);
  });

  it("ignores its own widget", () => {
    document.body.insertAdjacentHTML("beforeend", '<div data-janvaani><input aria-label="inside widget"></div>');
    expect(discover(document).some((t) => t.label === "inside widget")).toBe(false);
  });
});

describe("Google Forms style ARIA controls", () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div role="list">
        <div role="listitem"><div role="heading" aria-level="3">What is your name? *</div>
          <input type="text" class="whsOnd" aria-labelledby="none-such"></div>
        <div role="listitem"><div role="heading" id="q2">Which district do you live in?</div>
          <div role="radiogroup" aria-labelledby="q2">
            <div role="radio" data-value="Pune" aria-checked="false"></div>
            <div role="radio" data-value="Nashik" aria-checked="false"></div></div></div>
        <div role="listitem"><div role="heading">Which services did you use?</div>
          <div role="list">
            <div role="checkbox" aria-label="ASHA visit" aria-checked="false"></div>
            <div role="checkbox" aria-label="PHC" aria-checked="false"></div></div></div>
        <div role="listitem"><div role="heading">Tell us about your visit</div><textarea></textarea></div>
      </div>`;
    for (const el of document.querySelectorAll("[role=radio], [role=checkbox]")) {
      el.addEventListener("click", () => {
        if (el.getAttribute("role") === "radio") el.parentElement!.querySelectorAll("[role=radio]").forEach((r) => r.setAttribute("aria-checked", "false"));
        el.setAttribute("aria-checked", String(el.getAttribute("aria-checked") !== "true"));
      });
    }
  });

  it("reads questions from the list items and fills the ARIA widgets by clicking them", () => {
    const targets = discover(document);
    expect(targets.map((t) => [t.kind, t.label, t.options])).toEqual([
      ["text", "What is your name?", []], ["textarea", "Tell us about your visit", []],
      ["radio", "Which district do you live in?", ["Pune", "Nashik"]],
      ["checkbox_group", "Which services did you use?", ["ASHA visit", "PHC"]],
    ]);
    const { filled } = fillAll(targets, [{ field_id: "f2", value: "Nashik" }, { field_id: "f3", value: ["PHC"] },
      { field_id: "f0", value: "सुनीता पाटील" }]);
    expect(filled).toBe(3);
    expect(document.querySelector("[data-value=Nashik]")!.getAttribute("aria-checked")).toBe("true");
    expect(document.querySelector("[aria-label=PHC]")!.getAttribute("aria-checked")).toBe("true");
    expect((document.querySelector("input") as HTMLInputElement).value).toBe("सुनीता पाटील");
  });
});

describe("Greenhouse and Workday style markup", () => {
  it("reads labels from field containers and automation ids", () => {
    document.body.innerHTML = `
      <div class="field"><label>LinkedIn Profile</label><input type="text" name="job_application[answers_attributes][0][text_value]"></div>
      <div data-automation-id="formField-legalName"><div><label data-automation-id="formLabel">Given Name(s)</label></div>
        <div><input data-automation-id="legalNameSection_firstName" aria-required="true"></div></div>`;
    const targets = discover(document);
    expect(targets.map((t) => [t.label, t.required])).toEqual([["LinkedIn Profile", false], ["Given Name(s)", true]]);
  });
});

describe("React-controlled inputs", () => {
  it("updates React state, not just the DOM value", async () => {
    let seen: Record<string, string> = {};
    function Form() {
      const [name, setName] = useState("");
      const [about, setAbout] = useState("");
      const [role, setRole] = useState("");
      seen = { name, about, role };
      return (
        <form>
          <label htmlFor="n">Name</label><input id="n" value={name} onChange={(e) => setName(e.target.value)} />
          <label htmlFor="a">About you</label><textarea id="a" value={about} onChange={(e) => setAbout(e.target.value)} />
          <label htmlFor="r">Role</label>
          <select id="r" value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="">Pick one</option><option value="eng">Engineer</option><option value="pm">Product manager</option>
          </select>
        </form>
      );
    }
    document.body.innerHTML = '<div id="root"></div>';
    const root = createRoot(document.getElementById("root")!);
    await act(async () => root.render(<Form />));
    const targets = discover(document);
    let filled = 0;
    act(() => {
      filled = fillAll(targets, [{ field_id: "f0", value: "Ravi Kumar" }, { field_id: "f1", value: "I build things." },
        { field_id: "f2", value: "Product manager" }]).filled;
    });
    expect(filled).toBe(3);
    expect(seen).toEqual({ name: "Ravi Kumar", about: "I build things.", role: "pm" });
    expect((document.getElementById("n") as HTMLInputElement).value).toBe("Ravi Kumar"); // React did not reset it
    root.unmount();
  });
});

describe("dictation into an essay box", () => {
  it("reads the box's word limit from its question", async () => {
    const { wordLimit } = await import("../src/fill");
    expect(wordLimit("Describe a result that turned out to be wrong. (up to 150 words)")).toBe(150);
    expect(wordLimit("Your motivation (max 80 words)")).toBe(80);
    expect(wordLimit("Why do you want to work with us?")).toBeUndefined();
  });

  it("adds each phrase after what is already written, including the person's own typing", () => {
    document.body.innerHTML = `<label for="q">Describe a result (up to 150 words)</label><textarea id="q"></textarea>`;
    const [box] = discover(document);
    const expected = new Map([[box.el, stateOf(box)]]);
    apply([box], [{ op: "append", field_id: box.id, value: "My mesh was too coarse." }], [], expected);
    (box.el as HTMLTextAreaElement).value += " I checked it twice.";
    expected.set(box.el, stateOf(box)); // what the content script does before each dictated phrase
    apply([box], [{ op: "append", field_id: box.id, value: "Refining it fixed the error" }], [], expected);
    expect((box.el as HTMLTextAreaElement).value).toBe("My mesh was too coarse. I checked it twice. Refining it fixed the error");
  });
});

describe("what is sent to the server", () => {
  it("cuts a very long dropdown to the server's limits instead of having the request refused", async () => {
    const { MAX_OPTIONS, MAX_OPTION_CHARS } = await import("../src/discover");
    const opts = Array.from({ length: MAX_OPTIONS + 50 }, (_, i) => `<option>${"x".repeat(MAX_OPTION_CHARS + 10)}${i}</option>`).join("");
    document.body.innerHTML = `<label for="c">Country</label><select id="c"><option value="">Select…</option>${opts}</select>`;
    const [field] = schema(discover(document));
    expect(field.options).toHaveLength(MAX_OPTIONS);
    expect(Math.max(...field.options.map((o) => o.length))).toBe(MAX_OPTION_CHARS);
  });
});

describe("Lever style markup", () => {
  const LEVER = `
    <ul>
      <li class="application-question"><label><div class="application-label">Current location <span class="required">✱</span></div>
        <div class="application-field"><input class="location-input" id="loc" type="text" name="location" required>
          <input id="selected-location" type="hidden" name="selectedLocation">
          <div class="dropdown-container" style="display:none"><div class="dropdown-results"></div></div></div></label></li>
      <li class="application-question custom-question"><div><div class="application-label full-width text">
        <div class="text">Will you now or in the future require visa sponsorship?<span class="required">✱</span></div></div>
        <div class="application-field full-width"><input class="card-field-input" type="text" placeholder="Type your response" name="cards[x][field0]"></div></div></li>
    </ul>`;

  it("reads custom questions that have no <label>, next to their box", () => {
    document.body.innerHTML = LEVER;
    expect(discover(document).map((t) => [t.label, t.required])).toEqual([
      ["Current location", true], ["Will you now or in the future require visa sponsorship?", false]]);
  });

  it("types into the location box without a blur, then picks the suggestion the page offers", async () => {
    const { pickSuggestion } = await import("../src/fill");
    document.body.innerHTML = LEVER;
    const input = document.getElementById("loc") as HTMLInputElement;
    const box = input.parentElement!.querySelector(".dropdown-container") as HTMLElement;
    // Lever: a blur with the list open wipes the box; a key press searches; mousedown on a result picks it
    input.addEventListener("input", () => { box.style.display = "block"; });
    input.addEventListener("blur", () => { if (box.style.display === "block") input.value = ""; });
    input.addEventListener("keydown", () => setTimeout(() => {
      box.firstElementChild!.innerHTML = `<div class="dropdown-location">Punel, Somewhere</div><div class="dropdown-location">Pune, Maharashtra, India</div>`;
      box.querySelectorAll(".dropdown-location").forEach((o) => o.addEventListener("mousedown", () => {
        input.value = o.textContent!; box.style.display = "none"; (document.getElementById("selected-location") as HTMLInputElement).value = "{}";
      }));
    }, 50));
    const [loc] = discover(document);
    expect(fillAll([loc], [{ field_id: loc.id, value: "Pune" }]).filled).toBe(1);
    expect(input.value).toBe("Pune");
    expect(await pickSuggestion(loc, "Pune", 1000)).toBe(true);
    expect(input.value).toBe("Pune, Maharashtra, India");
    expect((document.getElementById("selected-location") as HTMLInputElement).value).toBe("{}");
  });

  it("picks nothing when no suggestion holds what was said", async () => {
    const { pickSuggestion } = await import("../src/fill");
    document.body.innerHTML = LEVER;
    const [loc] = discover(document);
    expect(await pickSuggestion(loc, "Pune", 300)).toBe(false);
  });
});
