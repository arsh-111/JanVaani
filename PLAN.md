# Feature 1 — Multi-slot burst extraction

A single family turn can fill up to five independently evidenced CBAC fields. For the supplied Marathi example, mock mode must save `name="रमेश पाटील"`, `age=54`, `sex="M"`, `a2_tobacco="daily"`, and `a3_alcohol="N"`. It must also derive `a1_age=2`, refresh the official PDF once, and make one navigation decision.

The existing rules already extract `daily` from `हो रोज विडी ओढतो` and `N` from `दारू नाही पीत`. On the full utterance both are ambiguous, and `_name()` returns `none`. Isolate evidence **before** invoking the existing field extractors. This plan uses the supplied requirements because `todo.md` was misplaced.

## 1. Exact data flow and module boundaries

1. **Route by speaker first.** Keep command handling and `dialogue.split_turns()` in `_handle_final()`. In `_turn()`, run `classify()` once per conversational turn. ASHA questions and fillers keep their current routes. For a family statement, check for a burst **before** the no-pointer heuristic that converts an unanswered topic into an ASHA question. Preserve that heuristic for cases such as `दारू पिटका.`. Call `detect()` and `observe_language()` once per family turn and retain the existing deferred STT restart.
2. **Put field segmentation and evidence rules in a new `burst.py`.** Return raw character spans into the original turn. Treat commas, sentence boundaries, conjunctions, and contrast words such as `पण`, `लेकिन`, and `but` as possible boundaries. Split when the adjoining material identifies a distinct field. Also recognize adjacent explicit carriers in unpunctuated STT, such as `माझं नाव रमेश पाटील वय ५४`. Keep same-field lists, grouped phone digits, spoken numbers, address fragments, and repeated names together. Preserve negation with its predicate.
3. **Require two distinct field attempts to enter the burst path.** A clearly delimited answer to the active pointer can supply one attempt, as in `52, female` with `pointer="age"`. Filler, repeated cues for the same field, and permissive free-text matches cannot supply the second. Make this decision before filtering completed or invalid fields. Once a genuine multi-field turn is recognized, process its clauses even if only one survives validation. For a single-field turn, pass the **original, unsplit text** to `answer()`, including its existing `needs_ai()` and background `_refine()` behavior.
4. **Use `dialogue.topic_scores()` to suggest fields and `extraction.extract()` to produce values.** `PERSONAL`, fuzzy keyword matches, and a successful `extract()` are insufficient evidence by themselves. Give each volunteered field a clause-local evidence rule.
   - For `name` and `address`, use identifying phrases from `NAME_CARRIERS` and `PLACE_CARRIERS`. Their filler entries such as `हो`, `जी`, `okay`, and `आहे` cannot identify a field. Require age wording or an age construction for `age`, a respondent sex term for `sex`, a phone or ID carrier for numbers, and waist wording or an unambiguous measurement for `a4_waist`. Reject another person's demographics or a measurement explicitly described as height.
   - For clinical items, require the subject, topic, polarity, and any qualifier the form asks for. Tobacco needs a product/use cue and a supported frequency. An affirmative daily-alcohol answer needs evidence of daily use. Family history needs a family or qualifying kinship cue **and** a covered condition in the same assertion. A volunteered prolonged cough needs duration evidence. B2 items need their specific symptom and applicable sex. Apply the same principle to activity, cooking fuel, and occupational exposure. Leave uncertain fields open.
   - Bare `हो`, `नाही`, `yes`, `no`, or `52` can answer only the actual pointer. A nearby affirmative cannot supply polarity for another clause. Conflicting values for one field stay unresolved. Apply these checks before offering an unresolved field to an LLM.
5. **Stage and validate against the evolving record.** Discover candidates from `load_form()["by_id"]` so a B2 field can be discovered before a later `female` clause. Exclude derived fields, volunteered general/profile fields, completed fields in `DONE_STATUSES`, parked fields (`needs_review`, `manual_pending`, `skipped_by_worker`), and already populated answers in older records. Apply `sex` before waist or B2, call `applies()` and `validate_field()` against the staged answers, and derive `a1_age` immediately after age. Reuse the existing B2 cleanup for non-female sex. Preserve the current rule that a standalone waist measurement can be saved before sex is known. Use `scoring.compute()` on the final accepted state. Reserve capacity for a valid pointer answer and required dependencies, then take remaining valid fields in utterance order, up to five.

## 2. Function signatures, state transitions, and WebSocket contracts

The new interfaces are internal except for the additive WebSocket fields. `Answers` and `FieldMeta` denote the existing answer and per-field metadata dictionaries.

```python
# burst.py — pure functions, no database, WebSocket, or provider calls
def split_clauses(text: str) -> list[Clause]: ...
def plan_burst(text: str, *, pointer: str | None,
               answers: Answers, meta: FieldMeta) -> BurstPlan | None: ...
def resolve_burst(plan: BurstPlan, *, answers: Answers, meta: FieldMeta,
                  confidence: float, spans: list[BurstSpan]) -> BurstResult: ...

# providers/base.py — concrete default returns None
async def extract_burst(self, candidate_fields: list[dict[str, Any]],
                        text: str, lang: str) -> list[BurstSpan] | None: ...

# InterviewSession
async def _resolve_burst(self, plan: BurstPlan, text: str,
                         confidence: float) -> BurstResult: ...
def _commit_burst(self, result: BurstResult, transcript_id: int) -> None: ...
def _extracted_event(self, fid: str, value: Any, conf: float,
                     method: str, text: str) -> dict[str, Any]: ...
async def advance(self, *, pdf_already_updated: bool = False) -> None: ...
```

`Clause` carries raw text and offsets. `BurstPlan` carries the original pointer, field-to-clause assignments, rule results, and unresolved candidates. `BurstSpan` contains exactly `field_id` and copied `text`. `BurstResult` contains ordered accepted values with evidence, confidence and method, derived changes, and the pointer outcome (`untouched`, `accepted`, or a specific failure, clarification, or skip).

**Optional Groq pass.** Implement `extract_burst()` on `GroqLLM`. Leave `MockLLM`, `AnthropicLLM`, and existing test fakes on the base default. Make at most one call for an evidenced burst with unresolved candidates, bounded by `asyncio.wait_for(..., settings.ai_refine_timeout_s)`. Request strict JSON of the form `{"items":[{"field_id":"name","text":"Kavita Pawar"}]}`, with candidate IDs enumerated, required properties, and extra properties forbidden. For this call, return `None` if strict schema mode is unavailable. Keep the existing Groq single-field JSON fallback intact.

For every returned item, run `verify_span(item.text, original_turn)` **and** verify it within the assigned clause and value position. For free text, tidy and validate the verified span. For structured fields, derive the typed value with the existing extractor and check polarity, subject, units, and conflicts against the complete clause. Reject unknown IDs, duplicate or conflicting proposals, invented spans, or words borrowed from another field. Provider timeout, malformed output, or rejection leaves independently verified rule results available. Burst processing completes before publishing accepted fields, so it schedules no per-field background refinements.

**Persistence and publication.** Keep one full `Transcript` per family turn. Use its explicit ID for every `ExtractedAnswer` row. Store each owning clause in `field_meta[fid]["transcript"]` for review and set `volunteered` relative to the original pointer. Split `_accepted()` into reusable field effects and event construction, retaining its current single-field wrapper for `answer()` and `manual()`. Commit the burst's record changes and extraction rows together before emitting accepted values or `pdf_updated`. Recheck eligibility against current session state after any provider wait so a pause, review, worker edit, or pointer change cannot apply a stale result.

| Contract | Current behavior | Burst behavior |
|---|---|---|
| `final_transcript` | One speaker turn with scalar `field_id`, `mapped_to`, `volunteered`, and language metadata. | Still one full turn. Add `burst: true` and `mapped_fields: string[]` containing accepted IDs only, in application order. `mapped_to` and `field_id` identify the attempted pointer, otherwise the first accepted field, otherwise `null`. Ordinary turns retain their existing payloads. |
| `answer_extracted` | One field with its value, labels, displays, confidence, badge, method, transcript, warnings, and score. | One event per accepted field, with all existing keys. Add `burst: true` and the shared `transcript_id`. Use the field's evidence clause, its own `volunteered` flag, and the final batch score. Include `derived_answers` on age and `cleared_fields` on sex when applicable so the frontend draft matches the record. |
| `progress` | `_accepted()` emits it for each answer. | Emit once after all accepted events. Compute from final `applicable_fields()` and statuses, including any change in the B2 denominator. |
| `pdf_updated` | `_accepted()` emits it before `advance()` saves. | Emit `{"type":"pdf_updated"}` once after persistence and progress. The next PDF or page-image request reads the complete batch. |
| `advance()` and recovery | Every `_accepted()` advances, and manual mode normally emits `awaiting`. | Make one terminal decision. On success, call `advance(pdf_already_updated=True)` once from the original pointer. Auto mode asks the next eligible question. Manual mode clears the pointer and emits one `awaiting`. If completion produces `done`, carry `pdf_already_updated: true` through `finish()` so the reducer avoids a second PDF-version increment. |

When the pointer was **untouched**, leave its status and attempts alone and continue in form order, as selected. The pointer remains eligible when navigation wraps. When the pointer was **actually attempted and failed**, save valid siblings and flush progress and PDF once, then issue only its existing `reask()`, `clarify()`, or manual-entry transition. Preserve retry limits, silent manual hints, and required/optional skip behavior. If no field changed, emit no PDF update. Below `CONF_REJECT`, accept no burst values and make no AI call. Use the existing low-confidence and noise path once for an attempted pointer.

**Frontend and demo.** Add optional `mappedFields?: string[]` and `burst?: boolean` to `Message`. In `onEvent()` and `Conversation`, show one family bubble with a localized chip per accepted field, using the existing form labels. An explicitly empty burst mapping renders zero success chips. Older events still use `mappedTo`. Retain the per-field confirmation bubbles, speaker toggle, and current `App.tsx` TTS handling. Add optional `bursts` fixtures keyed by conversation language, including a code-mixed example. Show the active-language demo chip in `MockPanel` even when `fieldId` is `null`. Open the mock demo panel by default so one tap sends one ordinary `utterance`. Add the label in Marathi, Hindi, and English and keep autoplay on its existing script.

## 3. Edge-case acceptance matrix

| Utterance or condition | Expected result |
|---|---|
| `माझं नाव रमेश पाटील, वय ५४, पुरुष, आणि हो रोज विडी ओढतो पण दारू नाही पीत` | Five accepted fields as listed above. With the six demo prefills, progress is `11/36`, score is `4`, and auto mode advances from `name` to `identifier`. |
| `मेरा नाम सीमा पाटिल है, उम्र बावन साल, महिला` | `name="सीमा पाटिल"`, `age=52`, `sex="F"`, and derived `a1_age=2`. One language observation. |
| `माझं नाव रमेश पाटील वय ५४` | Explicit age carrier starts a new clause without punctuation. Name and age both succeed. |
| `52 years, female, waist 88 cm` and `waist 88 cm, 52 years, female` | Both yield age `52`, sex `F`, waist `88`, A1 score `2`, and waist score `1`. Sex is applied before waist in both orders. |
| `No breast lump, age 52, female` | Save `b2_breast_lump="N"` after sex. With `male` instead, omit B2. With sex still unknown, leave B2 pending. |
| `मेरी age 52 years है, mobile number 98765 43210` | `age=52` and `telephone="9876543210"`. The age digits never enter the phone value. |
| `firewood आणि गॅस` at `c_cooking_fuel` | Existing single-field path returns `["firewood","lpg"]`. No burst call. |
| `हो`, `नाही`, `yes`, `no`, or `52` | Only the open pointer can receive the reply. With no pointer, emit `unmapped`. `52, female` can supply age only if age was open. |
| `वय ५२, मला शुगर आहे, पुरुष` | Accept age and sex. Leave `a6_family_history` open. In `वय ५२, हो वडिलांना बीपी आहे`, the explicit relative and condition support family history `Y`. |
| `Age 52, I have a cough, I drink alcohol` | Save age. A cough without duration and drinking without frequency do not establish the corresponding volunteered CBAC answers. |
| `Age 140, female, waist 88 cm` | With age open, save sex and waist, then re-ask age once. With an unrelated pointer, drop invalid volunteered age and continue without incrementing pointer attempts. |
| `Age 52 or 54, female` | Save sex. Clarify once if age is open. Otherwise age remains pending. An LLM cannot select one of the conflicting numbers. |
| `Achha ji listen, my name is Kavita Pawar okay` at `name` | Immediate amber rule answer, then the existing background `_refine()`. Exact `ai.calls == [("name", original_text)]`. Clean `My name is Kavita Pawar` makes zero AI calls. |
| `My name is Kavita Pawar listen, age 52, female` | Verified `Kavita Pawar` can resolve the messy name. Invented `Kavita Patil`, copied `female` as the name, malformed JSON, or timeout cannot. Age and sex still commit. |
| `तुमचं वय किती? बावन्न वर्षे, महिला` | Two conversational transcripts, one ASHA question and one family burst. Both extracted answers link to the family transcript. |
| `[noisy] age 52, female` with age open | Zero accepted values, one low-confidence handling for age, and zero PDF updates. Repeating a completed burst also produces zero duplicate extraction rows. |

## 4. Sequential build order and verification

Check off each item once its implementation and verification pass, in order. Backend commands run from `backend/` with `AI_MODE=mock`. Frontend commands run from `frontend/`.

- [ ] **1. Pin legacy behavior.** Add single-turn event-order and count assertions for clean and messy names, manual entry, and single volunteered answers. Establish the baseline before routing changes.
  - `python -m pytest -q tests/test_ai_extraction.py tests/test_manual_mode.py tests/test_language.py tests/test_integration.py tests/test_voice.py`
  - `npm test -- src/lib/sessionMachine.test.ts src/lib/manualMode.test.tsx src/lib/refine.test.ts`
- [ ] **2. Build the pure extractor.** Add `tests/test_burst.py` with parameterized segmentation, cue ownership, conflicting values, protected statuses, five-field cap, and forward and reverse dependency cases. Exercise the active form and existing validators.
  - `python -m pytest -q tests/test_burst.py tests/test_names.py tests/test_extraction.py tests/test_validation_scoring.py`
- [ ] **3. Separate acceptance from navigation.** Factor shared field effects and event construction while keeping single-field behavior green. Cover derived age, sex cleanup, stored evidence, foreground acceptance, and background refinement.
  - `python -m pytest -q tests/test_ai_extraction.py tests/test_integration.py tests/test_manual_mode.py tests/test_awaiting_sections.py`
- [ ] **4. Wire deterministic bursts end to end.** Add `tests/test_burst_session.py` using the existing `say()` ping/pong helper. Assert exact event order and counts, transcript linkage, untouched and failed pointers, language hysteresis, manual silence, terminal completion, and reconnect. At the first `pdf_updated`, fetch the official PDF and check filled text and score marks against layout coordinates.
  - `python -m pytest -q tests/test_burst_session.py tests/test_language.py tests/test_voice.py tests/test_pause.py tests/test_resume.py tests/test_official_pdf.py`
- [ ] **5. Add the bounded provider fallback.** Add `tests/test_burst_provider.py` using `httpx.MockTransport` and a burst-capable fake. Cover strict schema, a valid span, wrong-clause evidence, unsupported IDs, duplicate IDs, malformed JSON, 429, timeout, stale results, and zero calls on a clean burst.
  - `python -m pytest -q tests/test_burst_provider.py tests/test_burst_session.py tests/test_ai_extraction.py`
- [ ] **6. Ship chips and the one-tap demo.** Extend reducer and conversation tests for legacy payloads, accepted-only chips, translations, derived values, and a single PDF-version increment through `done`. Add `MockPanel.test.tsx` for one click with no open pointer. Run every new demo fixture through mock WebSocket extraction.
  - `npm test -- src/lib/sessionMachine.test.ts src/lib/manualMode.test.tsx src/lib/refine.test.ts src/components/MockPanel.test.tsx`
  - `python -m pytest -q tests/test_burst_session.py`
- [ ] **7. Pass the release gate.** Run the full mock backend suite from the repository root, then run the full frontend suite and build. In a fresh mock interview, tap the Marathi fixture once and verify five mapped chips, one progress change, and all five answers visible on the same official PDF refresh.
  - `docker compose run --build --rm -e AI_MODE=mock backend python -m pytest -q`
  - `npm test`
  - `npm run build`
