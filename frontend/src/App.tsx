import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { api, ApiError, auth, pdfUrl, wsUrl, type User } from "./lib/api";
import { LevelMonitor, startMic, type MicHandle } from "./lib/audio";
import { LANGS, langName, t, type Lang } from "./lib/i18n";
import { offline, syncOffline } from "./lib/offline";
import { initialState, reducer, type ConvMode, type InterviewMode, type Texts } from "./lib/sessionMachine";
import { browserSttSupported, setTtsMode, speak, startBrowserStt } from "./lib/speech";
import { AnswerInput } from "./components/AnswerInput";
import { Collapsible } from "./components/Collapsible";
import { Conversation } from "./components/Conversation";
import { LoginDialog } from "./components/LoginDialog";
import { MockPanel, type Fixtures } from "./components/MockPanel";
import { ProgressBar } from "./components/ProgressBar";
import { ReaskDialog } from "./components/ReaskDialog";
import { ReviewModal } from "./components/ReviewModal";
import { Supervisor } from "./components/Supervisor";

interface Health { mock: boolean; stt: { active: string; warning: string | null }; tts: { active: string }; warnings: string[] }

export default function App() {
  // Screen language: what the ASHA reads. Conversation language: what Janwani speaks/listens in ("auto" follows the family).
  const [lang, setLang] = useState<Lang>(() => (localStorage.getItem("janwani.lang") as Lang) || "mr");
  const [convMode, setConvMode] = useState<ConvMode>(() => (localStorage.getItem("janwani.convMode") as ConvMode) || "auto");
  const [switchMsg, setSwitchMsg] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(auth.user);
  const [health, setHealth] = useState<Health | null>(null);
  const [fixtures, setFixtures] = useState<Fixtures | null>(null);
  const [showLogin, setShowLogin] = useState(false);
  const [showReview, setShowReview] = useState(false);
  const [online, setOnline] = useState(typeof navigator === "undefined" ? true : navigator.onLine);
  const [micDenied, setMicDenied] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [autoplay, setAutoplay] = useState(false);
  const [showRemaining, setShowRemaining] = useState(false);
  const [fieldLabels, setFieldLabels] = useState<Record<string, Texts>>({});
  // Interview mode: "manual" = Janwani listens to the ASHA <-> family conversation; "auto" = Janwani asks aloud.
  const [mode, setMode] = useState<InterviewMode>(() => (localStorage.getItem("janwani.mode") as InterviewMode) || "manual");
  const [typing, setTyping] = useState(false);
  const [silenceMsg, setSilenceMsg] = useState<string | null>(null);
  const [pdfSrc, setPdfSrc] = useState<string | null>(null);
  const [s, dispatch] = useReducer(reducer, initialState);

  const ws = useRef<WebSocket | null>(null);
  const mic = useRef<MicHandle | null>(null);
  const browserStt = useRef<{ stop(): void; pause(p: boolean): void } | null>(null);
  const speakingRef = useRef(false);
  const stateRef = useRef(s);
  stateRef.current = s;
  const langRef = useRef(lang);
  langRef.current = lang;
  // Auto-detect starts in Marathi (priority language) whatever the screen language, then follows the family.
  // Starting in the screen language (e.g. English) made Sarvam romanise the opening Marathi turns.
  const activeLang: Lang = s.activeLang ?? (convMode === "auto" ? "mr" : convMode);
  const activeLangRef = useRef(activeLang);
  activeLangRef.current = activeLang;
  const sttModeRef = useRef<string | null>(null);
  const convModeRef = useRef(convMode);
  convModeRef.current = convMode;
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const scriptPos = useRef<Record<string, number>>({});

  useEffect(() => { localStorage.setItem("janwani.lang", lang); document.documentElement.lang = lang; }, [lang]);
  useEffect(() => { localStorage.setItem("janwani.convMode", convMode); }, [convMode]);
  useEffect(() => { localStorage.setItem("janwani.mode", mode); dispatch({ type: "setMode", mode }); }, [mode]);
  useEffect(() => {
    api<Health>("/api/health").then((h) => { setHealth(h); setTtsMode(h.tts.active === "sarvam" ? "sarvam" : "browser"); }).catch(() => setHealth(null));
    api<Fixtures>("/api/mock/fixtures").then(setFixtures).catch(() => undefined);
    api<{ fields: { id: string; label: Texts }[] }>("/api/form")
      .then((f) => setFieldLabels(Object.fromEntries(f.fields.map((x) => [x.id, x.label])))).catch(() => undefined);
  }, []);

  // ---------------------------------------------------------------- transport
  const send = useCallback((msg: object) => {
    const sock = ws.current;
    if (sock && sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(msg));
    else if (stateRef.current.recordId) void offline.queue(stateRef.current.recordId, msg);
  }, []);

  const say = useCallback(async (text: string, speakLang?: Lang) => {
    speakingRef.current = true;
    setSpeaking(true);
    browserStt.current?.pause(true); // don't transcribe our own voice
    try { await speak(text, speakLang ?? activeLangRef.current); } finally {
      speakingRef.current = false;
      setSpeaking(false);
      browserStt.current?.pause(false); // re-open the mic
    }
  }, []);

  const stopAudio = () => {
    mic.current?.stop(); mic.current = null;
    browserStt.current?.stop(); browserStt.current = null;
  };

  const openAudio = useCallback(async (active: string) => {
    stopAudio();
    sttModeRef.current = active;
    if (active === "mock") return;
    const monitor = new LevelMonitor({
      onSpeechEnd: () => send({ type: "speech_end" }),
      onSilence: () => {
        const st = stateRef.current;
        // In Listen mode pauses are normal (the ASHA is thinking/writing): Janwani never speaks up.
        if (modeRef.current === "auto" && st.phase === "listening" && !speakingRef.current) {
          setSilenceMsg(t(langRef.current, "silence"));
          void say(t(activeLangRef.current, "silence"), activeLangRef.current);
        }
      },
      onNoisy: () => dispatch({ type: "server", event: { type: "noise", text: t(langRef.current, "noisy") } }),
    });
    if (active === "browser") {
      if (!browserSttSupported()) { setMicDenied(true); return; }
      // Web Speech recognises one language at a time: use the active conversation language and restart on a switch.
      browserStt.current = startBrowserStt(activeLangRef.current,
        (text, final, confidence) => {
          setSilenceMsg(null);
          if (final) send({ type: "browser_transcript", text, final: true, confidence });
          else dispatch({ type: "server", event: { type: "partial_transcript", text } });
        },
        (err) => { if (err === "not-allowed" || err === "service-not-allowed") setMicDenied(true); });
    }
    try {
      mic.current = await startMic({
        onLevel: (rms) => monitor.feed(rms),
        onChunk: (pcm) => {
          if (active === "browser" || speakingRef.current) return; // browser STT reads the mic itself
          const sock = ws.current;
          if (sock && sock.readyState === WebSocket.OPEN) sock.send(pcm);
          else if (stateRef.current.recordId) void offline.saveAudio(stateRef.current.recordId, pcm);
        },
      });
    } catch {
      if (active !== "browser") setMicDenied(true);
    }
  }, [say, send]);

  const connect = useCallback((recordId: string) => {
    const sock = new WebSocket(wsUrl(`/ws/session/${recordId}?token=${encodeURIComponent(auth.token || "")}&lang=${activeLangRef.current}&conv=${convModeRef.current}&mode=${modeRef.current}`));
    ws.current = sock;
    sock.onopen = async () => {
      for (const q of await syncOffline(auth.token)) if (q.recordId === recordId) sock.send(JSON.stringify(q.msg));
    };
    sock.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      dispatch({ type: "server", event: ev });
      if (ev.type === "session") void openAudio(ev.stt?.active ?? "mock");
      if (ev.type === "stt_error" && ev.fallback === "browser") void openAudio("browser");
      // Janwani only speaks when it is the interviewer (auto mode). In Listen mode problems are silent hints.
      if ((ev.type === "reask" || ev.type === "manual_entry") && !ev.silent) void say(ev.text, ev.lang);
      if (ev.type === "question") {
        setSilenceMsg(null); setTyping(false);
        if (ev.source === "janwani") void say(ev.text, ev.lang); // auto mode: actually ask the question aloud
      }
      if (ev.type === "mode") setMode(ev.mode);
      if (ev.type === "language" && ev.switched) setSwitchMsg(t(langRef.current, modeRef.current === "manual" ? "switchedListen" : "switched", { lang: langName(ev.active) }));
      if (ev.type === "done") { setShowReview(true); }
    };
    sock.onclose = () => { if (ws.current === sock) ws.current = null; };
  }, [openAudio, say]);

  const start = async () => {
    if (!auth.token || !user) { setShowLogin(true); return; }
    try {
      const r = await api<{ record_id: string }>("/api/sessions", { method: "POST", json: { lang: convMode === "auto" ? "mr" : convMode } });
      scriptPos.current = {};
      dispatch({ type: "start", recordId: r.record_id });
      setShowReview(false);
      connect(r.record_id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) { auth.clear(); setUser(null); setShowLogin(true); }
      else dispatch({ type: "server", event: { type: "error", message: (e as Error).message } });
    }
  };

  useEffect(() => () => { stopAudio(); ws.current?.close(); }, []);

  // Respondent switched language (auto mode) or ASHA changed it: restart browser recognition in the new language.
  useEffect(() => {
    if (sttModeRef.current === "browser" && browserStt.current) void openAudio("browser");
  }, [s.activeLang]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!switchMsg) return;
    const id = setTimeout(() => setSwitchMsg(null), 7000);
    return () => clearTimeout(id);
  }, [switchMsg]);

  const changeConvMode = (m: ConvMode) => {
    setConvMode(m);
    dispatch({ type: "setConvMode", mode: m });
    send({ type: "conv_lang", mode: m });
  };
  const changeMode = (m: InterviewMode) => {
    setMode(m);
    if (stateRef.current.recordId) send({ type: "mode", mode: m });
  };
  const relabel = (tid: number, speaker: "asha" | "family") => {
    dispatch({ type: "relabel", tid, speaker });
    send({ type: "relabel", transcript_id: tid, speaker });
  };
  const askThis = (fid: string) => { dispatch({ type: "clearHint" }); send({ type: "goto", field_id: fid }); };
  const ashaLines = (fid: string | null | undefined): string[] => {
    if (!fid) return [];
    const para = (fixtures?.asha?.[fid] as Record<string, string[]> | undefined)?.[activeLang] ?? [];
    const prompt = (s.question?.field_id === fid ? s.question.texts?.[activeLang] : undefined)
      ?? (s.awaiting?.suggested?.field_id === fid ? s.awaiting.suggested.texts?.[activeLang] : undefined);
    return [...para, ...(prompt ? [prompt] : [])];
  };

  // ---------------------------------------------------------------- offline drafts
  useEffect(() => {
    const up = () => { setOnline(true); const rid = stateRef.current.recordId;
      if (rid && !ws.current && !["review", "submitted", "idle"].includes(stateRef.current.phase)) connect(rid); };
    const down = () => setOnline(false);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => { window.removeEventListener("online", up); window.removeEventListener("offline", down); };
  }, [connect]);
  useEffect(() => {
    if (s.recordId) void offline.saveDraft(s.recordId, { answers: s.answers, progress: s.progress, question: s.question?.field_id, at: Date.now() });
  }, [s.recordId, s.answers, s.progress]);

  // ---------------------------------------------------------------- live PDF preview (debounced)
  useEffect(() => {
    if (!s.recordId) { setPdfSrc(null); return; }
    const id = setTimeout(() => setPdfSrc(pdfUrl(s.recordId!, s.pdfVersion, lang)), 700);
    return () => clearTimeout(id);
  }, [s.recordId, s.pdfVersion, lang]);

  // ---------------------------------------------------------------- mock auto-play
  useEffect(() => {
    if (!autoplay || !s.mock || !fixtures || s.mode !== "manual") return;
    if (s.phase === "review" || s.phase === "submitted") return;
    let text: string | undefined;
    if (!s.question && s.awaiting?.suggested) {
      text = ashaLines(s.awaiting.suggested.field_id)[0]; // the ASHA asks the next question
    } else if (s.question) {
      const fid = s.question.field_id; // the family answers it (scripted wrong answers first)
      const script = fixtures.demo_script[fid];
      const pos = scriptPos.current[fid] ?? 0;
      text = (Array.isArray(script) ? script[pos] : undefined) ?? fixtures.samples[fid]?.[activeLang]?.[0] ?? fixtures.samples[fid]?.en?.[0];
      if (text) {
        const id = setTimeout(() => { scriptPos.current[fid] = pos + 1; send({ type: "utterance", text }); }, s.hint ? 1800 : 1100);
        return () => clearTimeout(id);
      }
    }
    if (!text) return;
    const id = setTimeout(() => send({ type: "utterance", text }), 1100);
    return () => clearTimeout(id);
  }, [autoplay, s.mock, s.mode, s.question, s.awaiting, s.hint, s.phase, fixtures, activeLang, send]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!autoplay || !s.mock || !fixtures || s.mode !== "auto") return;
    const fid = s.reask?.field_id ?? s.question?.field_id;
    if (!fid || s.phase === "review" || s.phase === "submitted" || s.phase === "manual") return;
    const script = fixtures.demo_script[fid];
    const pos = scriptPos.current[fid] ?? 0;
    const list = Array.isArray(script) ? script : [];
    const text = list[pos] ?? fixtures.samples[fid]?.[activeLang]?.[0] ?? fixtures.samples[fid]?.en?.[0];
    if (!text) return;
    const id = setTimeout(() => { scriptPos.current[fid] = pos + 1; send({ type: "utterance", text }); }, s.reask ? 2200 : 900);
    return () => clearTimeout(id);
  }, [autoplay, s.mock, s.mode, s.question, s.reask, s.phase, fixtures, activeLang, send]);

  const running = !["idle", "submitted"].includes(s.phase);
  const isSupervisor = user?.role === "supervisor";
  const mockMode = health?.mock ?? s.mock;

  return (
    <div className="min-h-screen pb-10">
      <header className="sticky top-0 z-30 bg-white/95 shadow-sm backdrop-blur">
        <div className="mx-auto flex max-w-2xl items-center gap-3 px-4 py-2">
          <img src="/logo.svg" alt="" className="h-10 w-10" />
          <div className="flex-1">
            <h1 className="text-xl font-extrabold text-sky-900 leading-tight">Janwani <span className="font-normal text-slate-500">· जनवाणी</span></h1>
            <p className="text-[11px] text-slate-500">CBAC · NCD &amp; TB</p>
          </div>
          {user ? (
            <button onClick={() => { auth.clear(); setUser(null); stopAudio(); ws.current?.close(); dispatch({ type: "reset" }); }}
              className="min-h-12 rounded-xl px-2 text-sm text-slate-600" title={user.full_name}>{t(lang, "logout")}</button>
          ) : (
            <button onClick={() => setShowLogin(true)} className="min-h-12 rounded-xl px-2 text-sm font-semibold text-sky-800">{t(lang, "login")}</button>
          )}
        </div>
        <div className="mx-auto grid max-w-2xl grid-cols-2 gap-2 px-4 pb-2" title={t(lang, "langHelp")}>
          <label className="flex flex-col text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            🖥 {t(lang, "screenLang")}
            <select aria-label="screen language" data-testid="screen-lang" value={lang} onChange={(e) => setLang(e.target.value as Lang)}
              className="mt-0.5 min-h-12 rounded-xl border border-slate-300 bg-white px-2 text-base font-normal normal-case tracking-normal text-slate-900">
              {LANGS.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
          </label>
          <label className="flex flex-col text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            🗣 {t(lang, "convLang")}
            <select aria-label="conversation language" data-testid="conv-lang" value={convMode} onChange={(e) => changeConvMode(e.target.value as ConvMode)}
              className="mt-0.5 min-h-12 rounded-xl border border-slate-300 bg-white px-2 text-base font-normal normal-case tracking-normal text-slate-900">
              <option value="auto">{t(lang, "autoDetect")}{convMode === "auto" && running ? ` · ${langName(activeLang)}` : ""}</option>
              {LANGS.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
          </label>
        </div>
        {mockMode && (
          <div className="bg-violet-700 px-4 py-1.5 text-center text-sm font-bold text-white" data-testid="mock-banner">{t(lang, "mockBanner")}</div>
        )}
        {!online && <div className="bg-slate-800 px-4 py-1.5 text-center text-sm text-white" role="status">{t(lang, "offline")}</div>}
        {(health?.warnings ?? []).map((w) => <div key={w} className="bg-amber-100 px-4 py-1 text-center text-xs text-amber-900">{t(lang, "keyNotSet")}: {w}</div>)}
      </header>

      {isSupervisor ? <Supervisor lang={lang} /> : (
        <main className="mx-auto flex max-w-2xl flex-col gap-4 px-4 pt-5">
          <div className="rounded-2xl border border-slate-200 bg-white p-1" role="radiogroup" aria-label={t(lang, "mode")} data-testid="mode-select">
            <div className="grid grid-cols-2 gap-1">
              {(["manual", "auto"] as InterviewMode[]).map((m) => (
                <button key={m} type="button" role="radio" aria-checked={mode === m} data-testid={`mode-${m}`} onClick={() => changeMode(m)}
                  className={`min-h-12 rounded-xl px-3 text-sm font-bold ${mode === m ? "bg-sky-800 text-white" : "text-slate-700"}`}>
                  {m === "manual" ? "👂 " + t(lang, "modeManual") : "🗣 " + t(lang, "modeAuto")}
                </button>
              ))}
            </div>
            <p className="px-2 pb-1 pt-1.5 text-center text-xs text-slate-500">{t(lang, mode === "manual" ? "modeManualHelp" : "modeAutoHelp")}</p>
          </div>

          <div className="flex flex-col items-center gap-2">
            <button onClick={start} disabled={running} data-testid="start"
              className="flex h-28 w-28 flex-col items-center justify-center rounded-full bg-rose-600 text-white shadow-lg ring-8 ring-rose-100 transition active:scale-95 disabled:bg-rose-400">
              {running ? (
                <span className="relative flex h-10 w-10"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-white opacity-50" />
                  <svg viewBox="0 0 24 24" className="relative h-10 w-10" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V21h2v-3.1A7 7 0 0 0 19 11h-2z" /></svg></span>
              ) : (
                <svg viewBox="0 0 24 24" className="h-10 w-10" fill="currentColor"><circle cx="12" cy="12" r="6" /></svg>
              )}
              <span className="mt-1 text-sm font-bold">{s.phase === "connecting" ? t(lang, "connecting") : running ? t(lang, "listening") : t(lang, "start")}</span>
            </button>
            {s.phase === "submitted" && <button onClick={() => dispatch({ type: "reset" })} className="min-h-12 text-sm font-semibold text-sky-800 underline">{t(lang, "newInterview")}</button>}
            {!user && <p className="text-sm text-slate-500">{t(lang, "loginNeeded")}</p>}
          </div>

          <ProgressBar progress={s.progress} lang={lang} />

          {[s.banners.error, s.banners.stt, s.banners.provider, s.banners.noise, silenceMsg].filter(Boolean).map((b) => (
            <div key={b} className="rounded-xl bg-amber-100 px-3 py-2 text-sm text-amber-900" role="alert">{b}</div>
          ))}
          {switchMsg && <div className="rounded-xl bg-fuchsia-100 px-3 py-2 text-sm font-semibold text-fuchsia-900" role="status" data-testid="switch-banner">🔄 {switchMsg}</div>}
          {s.banners.warning && <div className="rounded-xl bg-amber-50 px-3 py-2 text-sm text-amber-900">⚠ {s.banners.warning}</div>}

          {s.question && s.phase !== "review" && s.phase !== "submitted" && (
            <div className="rounded-xl border-l-4 border-sky-700 bg-sky-50 p-3" data-testid="current-question">
              <div className="text-xs font-semibold uppercase tracking-wide text-sky-800" data-testid="question-source">
                {s.question.source === "janwani" ? "🗣 " + t(lang, "janwaniAsks") : s.question.source === "asha" ? "👂 " + t(lang, "ashaAsked") : t(lang, "currentQuestion")}
                {" · "}{s.question.labels?.[lang] ?? s.question.label} · {s.question.section}
              </div>
              <div className="mt-0.5 text-[11px] font-bold text-fuchsia-800" data-testid="ask-in">
                {convMode === "auto" ? t(lang, "autoActive", { lang: langName(activeLang) }) : t(lang, "askIn", { lang: langName(activeLang) })}
              </div>
              <div className="text-lg font-semibold text-slate-900" lang={activeLang} data-testid="question-text">{s.question.texts?.[activeLang] ?? s.question.text}</div>
              {activeLang !== lang && s.question.texts?.[lang] && (
                <div className="text-sm text-slate-500" data-testid="question-translation">↳ {s.question.texts[lang]}</div>
              )}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {s.mode === "auto" && <button onClick={() => void say(s.question!.texts?.[activeLang] ?? s.question!.text, activeLang)} className="min-h-12 rounded-xl bg-white px-3 text-sm ring-1 ring-sky-200">🔊</button>}
                <button onClick={() => setTyping((v) => !v)} className="min-h-12 rounded-xl bg-white px-3 text-sm ring-1 ring-sky-200">⌨ {t(lang, "typeInstead")}</button>
                <button onClick={() => send({ type: "skip", field_id: s.question!.field_id })} className="min-h-12 rounded-xl bg-white px-3 text-sm ring-1 ring-sky-200">{t(lang, "skip")} ›</button>
              </div>
              {s.hint && s.hint.field_id === s.question.field_id && (
                <div className="mt-3 rounded-xl border border-amber-300 bg-amber-50 p-3" data-testid="hint" role="status">
                  <div className="text-sm font-bold text-amber-900">⚠ {t(lang, "hintTitle")}</div>
                  <div className="text-sm text-amber-900">{s.hint.texts?.[lang] ?? s.hint.text}</div>
                  {s.hint.type === "reask" && s.hint.kind === "clarify" && (
                    <div className="mt-2"><AnswerInput fieldType="choice" options={s.hint.options} lang={lang}
                      onSubmit={(v) => send({ type: "manual", field_id: s.hint!.field_id, value: v })} /></div>
                  )}
                  {s.hint.type === "manual_entry" && (
                    <div className="mt-2"><AnswerInput fieldType={s.question.field_type} options={s.question.options} lang={lang}
                      onSubmit={(v) => send({ type: "manual", field_id: s.hint!.field_id, value: v })} /></div>
                  )}
                </div>
              )}
              {(typing || micDenied) && (
                <div className="mt-3">
                  {micDenied && <p className="mb-2 text-sm font-semibold text-rose-700">{t(lang, "micDenied")}</p>}
                  <AnswerInput key={s.question.field_id} fieldType={s.question.field_type} options={s.question.options} lang={lang}
                    onSubmit={(v) => send({ type: "manual", field_id: s.question!.field_id, value: v })} />
                </div>
              )}
            </div>
          )}

          {s.mode === "manual" && !s.question && running && !["review", "submitted", "connecting"].includes(s.phase) && (
            <div className="rounded-xl border-l-4 border-slate-400 bg-white p-3" data-testid="awaiting">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-700">
                <span className="relative flex h-3 w-3"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-75" /><span className="relative inline-flex h-3 w-3 rounded-full bg-sky-600" /></span>
                {t(lang, "waitingAsha")}
              </div>
              {s.unrecognised && (
                <div className="mt-2 rounded-xl border border-amber-300 bg-amber-50 p-2" data-testid="unrecognised">
                  <div className="text-sm font-bold text-amber-900">❓ {t(lang, "whichQuestion")}</div>
                  <div className="text-xs italic text-amber-900">“{s.unrecognised.text}”</div>
                  <div className="mt-1 flex flex-wrap gap-2">
                    {s.unrecognised.candidates.map((c) => (
                      <button key={c.field_id} onClick={() => askThis(c.field_id)} className="min-h-12 rounded-xl bg-white px-3 text-sm ring-1 ring-amber-300">{c.labels[lang] ?? c.field_id}</button>
                    ))}
                  </div>
                </div>
              )}
              {s.awaiting?.suggested && (
                <div className="mt-2">
                  <div className="text-[11px] font-bold uppercase tracking-wide text-slate-500">{t(lang, "suggestedNext")} · {s.awaiting.suggested.labels[lang]}</div>
                  <div className="text-base text-slate-900" lang={activeLang} data-testid="suggested-text">{s.awaiting.suggested.texts?.[activeLang]}</div>
                  {activeLang !== lang && <div className="text-sm text-slate-500">↳ {s.awaiting.suggested.texts?.[lang]}</div>}
                </div>
              )}
              {s.awaiting && s.awaiting.remaining.length > 0 && (
                <div className="mt-2">
                  <button onClick={() => setShowRemaining(!showRemaining)} className="min-h-12 text-sm font-semibold text-sky-800" aria-expanded={showRemaining}>
                    {showRemaining ? "▾" : "▸"} {t(lang, "remainingQs", { n: s.awaiting.remaining.length })}
                  </button>
                  {showRemaining && (
                    <div className="flex flex-wrap gap-1.5">
                      {s.awaiting.remaining.map((r) => (
                        <button key={r.field_id} onClick={() => askThis(r.field_id)} data-testid="remaining-item"
                          className="min-h-10 rounded-lg bg-slate-100 px-2 text-xs text-slate-800">{r.section} · {r.labels[lang]}</button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {s.mock && running && s.phase !== "review" && (
            <MockPanel fixtures={fixtures} fieldId={s.mode === "manual" ? s.question?.field_id ?? null : s.reask?.field_id ?? s.question?.field_id ?? null}
              lang={lang} convLang={activeLang}
              ashaLines={s.mode === "manual" ? ashaLines(s.question?.field_id ?? s.awaiting?.suggested?.field_id) : undefined}
              onSay={(text) => send({ type: "utterance", text })} autoplay={autoplay} setAutoplay={setAutoplay} disabled={!running} />
          )}

          <Collapsible title={t(lang, "conversation")} testId="conversation-panel"
            badge={s.messages.length || undefined}>
            <Conversation messages={s.messages} partial={s.partial} lang={lang} fieldLabels={fieldLabels} onRelabel={relabel} />
          </Collapsible>

          {s.phase === "review" && !showReview && (
            <button onClick={() => setShowReview(true)} className="min-h-12 rounded-xl bg-emerald-700 font-semibold text-white">{t(lang, "review")}</button>
          )}

          <Collapsible title={t(lang, "formPreview")} testId="form-panel"
            actions={pdfSrc && <a href={pdfSrc} target="_blank" rel="noreferrer" className="min-h-12 flex items-center text-sm font-semibold text-sky-800">{t(lang, "open")} ↗</a>}>
            {pdfSrc ? <iframe title="CBAC PDF preview" src={pdfSrc} className="h-[70vh] w-full rounded-xl border border-slate-200 bg-white" />
              : <div className="flex h-40 items-center justify-center rounded-xl border border-dashed border-slate-300 text-sm text-slate-400">PDF</div>}
          </Collapsible>

          <p className="text-center text-xs text-slate-500">{t(lang, "disclaimer")}</p>
        </main>
      )}

      <ReaskDialog reask={s.reask} manual={s.manual} question={s.question} lang={lang} speaking={speaking}
        onSpeak={(text, l) => void say(text, l)} onSkip={(fid) => { send({ type: "skip", field_id: fid }); dispatch({ type: "closeReask" }); dispatch({ type: "closeManual" }); }}
        onManual={(fid, v) => send({ type: "manual", field_id: fid, value: v })}>
        {s.mock && s.reask ? <MockPanel fixtures={fixtures} fieldId={s.reask.field_id} lang={lang} convLang={activeLang} onSay={(text) => send({ type: "utterance", text })}
          autoplay={autoplay} setAutoplay={setAutoplay} disabled={false} /> : null}
      </ReaskDialog>

      {showReview && s.recordId && (
        <ReviewModal recordId={s.recordId} lang={lang} onClose={() => setShowReview(false)}
          onPdf={() => dispatch({ type: "server", event: { type: "pdf_updated" } })}
          onSubmitted={() => { dispatch({ type: "submitted" }); stopAudio(); ws.current?.close(); }} />
      )}
      {showLogin && <LoginDialog lang={lang} onClose={() => setShowLogin(false)} onDone={(u) => { setUser(u); setShowLogin(false); }} />}
    </div>
  );
}
