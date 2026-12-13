import { Icon } from "./components/icons";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { authError } from "./lib/password";
import { extension } from "./lib/extension";
import { api, ApiError, auth, googleReturn, pdfUrl, wsUrl, type User } from "./lib/api";
import { LevelMonitor, startMic, type MicHandle } from "./lib/audio";
import { SpeechGate, type GateOptions } from "./lib/vad";
import { langName, t, type Lang } from "./lib/i18n";
import { offline, syncOffline } from "./lib/offline";
import { initialState, progressText, reducer, type ConvMode, type InterviewMode, type Texts } from "./lib/sessionMachine";
import { browserSttSupported, setSpeechRecord, setTtsMode, speak, startBrowserStt, stopSpeaking } from "./lib/speech";
import type { LibraryForm } from "./components/FormLibrary";
import { FormPicker } from "./components/FormPicker";
import { inlinePdfSupported, keepAwake } from "./lib/device";
import { AnswerInput } from "./components/AnswerInput";
import { Collapsible } from "./components/Collapsible";
import { Conversation } from "./components/Conversation";
import { FormPages } from "./components/FormPages";
import { LoginDialog, type LoginMode } from "./components/LoginDialog";
import { MockPanel, type Fixtures } from "./components/MockPanel";
import { Panel, PanelHeader } from "./components/Panel";
import { ProgressBar } from "./components/ProgressBar";
import { ReaskDialog } from "./components/ReaskDialog";
import { RemainingQuestions } from "./components/RemainingQuestions";
import { ReviewModal } from "./components/ReviewModal";
import { Settings } from "./components/Settings";
import { StopDialog } from "./components/StopDialog";
import { ConsentDialog, type Consent } from "./components/ConsentDialog";
import { WorkerDetails, type WorkerValues } from "./components/WorkerDetails";
import { Supervisor } from "./components/Supervisor";
import { ThemeToggle } from "./components/ThemeToggle";
import { Mark, Welcome } from "./components/Welcome";

interface Health { tts: { active: string } }

export default function App() {
  // Screen language: what the ASHA reads. Conversation language: what JanVaani speaks/listens in ("auto" follows the family).
  const [lang, setLang] = useState<Lang>(() => (localStorage.getItem("JanVaani.lang") as Lang) || "mr");
  const [convMode, setConvMode] = useState<ConvMode>(() => (localStorage.getItem("JanVaani.convMode") as ConvMode) || "auto");
  const [switchMsg, setSwitchMsg] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(auth.user);
  const [fixtures, setFixtures] = useState<Fixtures | null>(null);
  const [showLogin, setShowLogin] = useState(false);
  const [loginMode, setLoginMode] = useState<LoginMode>("login");
  const [loginError, setLoginError] = useState<string | null>(null); // e.g. a Google sign-in that was refused
  const [showReview, setShowReview] = useState(false);
  const [asking, setAsking] = useState(false); // consent notice before a new interview
  const [detailing, setDetailing] = useState(false); // the interviewer's own details, before the consent notice
  const worker = useRef<WorkerValues | null>(null);
  const [online, setOnline] = useState(typeof navigator === "undefined" ? true : navigator.onLine);
  const [micDenied, setMicDenied] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [autoplay, setAutoplay] = useState(false);
  const [fieldLabels, setFieldLabels] = useState<Record<string, Texts>>({});
  const [sectionTitles, setSectionTitles] = useState<Record<string, Texts>>({});
  const [formTitle, setFormTitle] = useState<Texts>({}); // the active form's short title (header)
  const [forms, setForms] = useState<LibraryForm[] | null>(null); // published forms a worker can start on
  const [formId, setFormId] = useState<string | null>(() => localStorage.getItem("JanVaani.formId"));
  // Interview mode: "manual" = JanVaani listens to the ASHA <-> family conversation; "auto" = JanVaani asks aloud.
  const [mode, setMode] = useState<InterviewMode>(() => (localStorage.getItem("JanVaani.mode") as InterviewMode) || "manual");
  const [typing, setTyping] = useState(false);
  const [silenceMsg, setSilenceMsg] = useState<string | null>(null);
  const [pdfSrc, setPdfSrc] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showStop, setShowStop] = useState(false);
  const inlinePdf = inlinePdfSupported(); // Android Chrome cannot show a PDF in the page: page images instead
  const [panel, setPanel] = useState<"conv" | "form" | null>(null); // dock overlays
  const [s, dispatch] = useReducer(reducer, initialState);

  const ws = useRef<WebSocket | null>(null);
  const mic = useRef<MicHandle | null>(null);
  const gateCfg = useRef<{ enabled: boolean; options: Partial<GateOptions> } | null>(null);
  const meterTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const browserStt = useRef<{ stop(): void; pause(p: boolean): void } | null>(null);
  const speakingRef = useRef(false);
  const monitorRef = useRef<LevelMonitor | null>(null); // silence/noise watch on the open mic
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

  useEffect(() => { localStorage.setItem("JanVaani.lang", lang); document.documentElement.lang = lang; }, [lang]);
  useEffect(() => { localStorage.setItem("JanVaani.convMode", convMode); }, [convMode]);
  useEffect(() => { localStorage.setItem("JanVaani.mode", mode); dispatch({ type: "setMode", mode }); }, [mode]);
  useEffect(() => {
    api<Health>("/api/health").then((h) => setTtsMode(h.tts.active === "sarvam" ? "sarvam" : "browser")).catch(() => undefined);
    api<Fixtures>("/api/mock/fixtures").then(setFixtures).catch(() => undefined);
  }, []);
  // Published forms to choose from (field workers): loaded on every login, so a form the supervisor has just
  // published is offered at once. The last choice is remembered on this device.
  useEffect(() => {
    if (!user || user.role === "supervisor") return;
    api<LibraryForm[]>("/api/forms").then((list) => {
      setForms(list);
      setFormId((cur) => (cur && list.some((f) => f.form_id === cur) ? cur : (list.find((f) => f.default) ?? list[0])?.form_id ?? null));
    }).catch(() => setForms(null));
  }, [user?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (formId) localStorage.setItem("JanVaani.formId", formId); }, [formId]);
  useEffect(() => { setSpeechRecord(s.recordId ?? null); }, [s.recordId]);
  // The interview's own form (title, question labels, sections): the record's version while interviewing, else
  // the chosen form's published version.
  useEffect(() => {
    const q = s.recordId ? `?record_id=${encodeURIComponent(s.recordId)}` : formId ? `?form_id=${encodeURIComponent(formId)}` : "";
    api<{ fields: { id: string; label: Texts }[]; sections?: { id: string; title: Texts }[]; short_title?: Texts; title?: Texts }>(`/api/form${q}`)
      .then((f) => {
        setFormTitle(f.short_title ?? f.title ?? {});
        setFieldLabels(Object.fromEntries(f.fields.map((x) => [x.id, x.label])));
        setSectionTitles(Object.fromEntries((f.sections ?? []).map((x) => [x.id, x.title])));
      }).catch(() => undefined);
  }, [user?.id, s.recordId, formId]);

  // ---------------------------------------------------------------- transport
  const send = useCallback((msg: object) => {
    const sock = ws.current;
    if (sock && sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(msg));
    else if (stateRef.current.recordId) void offline.queue(stateRef.current.recordId, msg);
  }, []);

  const sayGen = useRef(0);
  const pausedRef = useRef(false); // Stop pressed: no listening, no speaking until Continue / Resume
  const say = useCallback(async (text: string, speakLang?: Lang) => {
    if (pausedRef.current) return;
    const gen = ++sayGen.current; // a newer prompt replaces this one (speak() stops the old audio)
    speakingRef.current = true;
    setSpeaking(true);
    monitorRef.current?.hold(true); // our own prompt is not the worker's silence
    browserStt.current?.pause(true); // don't transcribe our own voice
    try { await speak(text, speakLang ?? activeLangRef.current); } finally {
      if (gen === sayGen.current) { // only the latest prompt re-opens the mic
        speakingRef.current = false;
        setSpeaking(false);
        monitorRef.current?.hold(false); // the answer window starts now
        browserStt.current?.pause(false);
      }
    }
  }, []);
  /** Skip: silence the question being read out at once, then let the backend move to the next one. */
  const skip = useCallback((fid: string) => {
    sayGen.current++;
    stopSpeaking();
    speakingRef.current = false;
    setSpeaking(false);
    monitorRef.current?.hold(false);
    browserStt.current?.pause(false);
    send({ type: "skip", field_id: fid });
  }, [send]);

  const stopAudio = () => {
    if (meterTimer.current) { clearInterval(meterTimer.current); meterTimer.current = null; }
    mic.current?.stop(); mic.current = null;
    monitorRef.current = null;
    void keepAwake(false);
    browserStt.current?.stop(); browserStt.current = null;
    stopSpeaking();
  };

  const openAudio = useCallback(async (active: string) => {
    stopAudio();
    sttModeRef.current = active;
    if (active === "mock") return;
    // Silence filter (server switch STT_SEND_SILENCE_FILTER): only audio around speech goes to the STT provider.
    const cfg = gateCfg.current;
    const gate = active !== "browser" && cfg?.enabled ? new SpeechGate(cfg.options) : null;
    if (gate) {
      let reported = { captured: 0, sent: 0 }; // metering only: seconds, never audio or text
      meterTimer.current = setInterval(() => {
        const d = { captured_ms: gate.capturedMs - reported.captured, sent_ms: Math.round(gate.sentMs - reported.sent) };
        if (d.captured_ms <= 0) return;
        reported = { captured: gate.capturedMs, sent: gate.sentMs };
        send({ type: "audio_meter", ...d });
      }, 15000);
    }
    const monitor = new LevelMonitor({
      onSpeechEnd: () => send({ type: "speech_end" }),
      onSilence: () => {
        const st = stateRef.current;
        // In Listen mode pauses are normal (the ASHA is thinking/writing): JanVaani never speaks up.
        if (modeRef.current === "auto" && st.phase === "listening" && !speakingRef.current) {
          setSilenceMsg(t(langRef.current, "silence"));
          void say(t(activeLangRef.current, "silence"), activeLangRef.current);
        }
      },
      onNoisy: () => dispatch({ type: "server", event: { type: "noise", text: t(langRef.current, "noisy") } }),
    });
    monitorRef.current = monitor;
    if (speakingRef.current) monitor.hold(true); // the first question is often already being read out
    if (active === "browser") {
      if (!browserSttSupported()) { setMicDenied(true); return; }
      // Web Speech recognises one language at a time: use the active conversation language and restart on a switch.
      browserStt.current = startBrowserStt(activeLangRef.current,
        (text, final, confidence) => {
          setSilenceMsg(null);
          monitorRef.current?.heard();
          if (final) send({ type: "browser_transcript", text, final: true, confidence });
          else dispatch({ type: "server", event: { type: "partial_transcript", text } });
        },
        (err) => { if (err === "not-allowed" || err === "service-not-allowed") setMicDenied(true); });
    }
    try {
      void keepAwake(true); // a locked screen would stop the microphone mid-interview
      mic.current = await startMic({
        onLevel: (rms) => monitor.feed(rms),
        onChunk: (pcm, rms) => {
          if (active === "browser") return; // browser STT reads the mic itself
          if (speakingRef.current) { gate?.mute(); return; } // never send (or pre-roll) JanVaani's own voice
          const out = gate ? gate.push(pcm, rms) : [pcm];
          if (gate?.isOpen) monitor.heard(); // the gate's adaptive level is the better judge of speech
          for (const c of out) {
            const sock = ws.current;
            if (sock && sock.readyState === WebSocket.OPEN) sock.send(c);
            else if (stateRef.current.recordId) void offline.saveAudio(stateRef.current.recordId, c);
          }
        },
      });
      // Time spent on the mic-permission prompt is not the worker's silence either.
      if (monitorRef.current === monitor && !speakingRef.current) monitor.reset();
    } catch {
      if (active !== "browser") setMicDenied(true);
    }
  }, [say, send]);

  const connect = useCallback((recordId: string, resume = false) => {
    // The login token is sent in the first message, not in the URL (URLs end up in server and proxy logs).
    const sock = new WebSocket(wsUrl(`/ws/session/${recordId}?lang=${activeLangRef.current}&conv=${convModeRef.current}&mode=${modeRef.current}${resume ? "&resume=1" : ""}`));
    ws.current = sock;
    sock.onopen = async () => {
      sock.send(JSON.stringify({ type: "auth", token: auth.token || "" }));
      for (const q of await syncOffline(auth.token)) if (q.recordId === recordId) sock.send(JSON.stringify(q.msg));
    };
    sock.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      dispatch({ type: "server", event: ev });
      // The server heard the worker: no "could not hear" until JanVaani speaks again.
      if (["speech_start", "partial_transcript", "final_transcript", "answer_extracted"].includes(ev.type)) monitorRef.current?.heard();
      if (ev.type === "session") {
        const g = ev.audio_gate;
        gateCfg.current = g ? { enabled: !!g.enabled, options: { preRollMs: g.pre_roll_ms, hangoverMs: g.hangover_ms, tailMs: g.tail_ms } } : null;
        void openAudio(ev.stt?.active ?? "mock");
      }
      if (ev.type === "stt_error" && ev.fallback === "browser") void openAudio("browser");
      // JanVaani only speaks when it is the interviewer (auto mode). In Listen mode problems are silent hints.
      if ((ev.type === "reask" || ev.type === "manual_entry") && !ev.silent) void say(ev.text, ev.lang);
      if (ev.type === "question") {
        setSilenceMsg(null); setTyping(false);
        // auto mode: ask aloud, with the natural lead-in for that language ("बरं.", "अच्छा जी।", "Alright, next one.")
        if (ev.source === "JanVaani") void say(ev.spoken?.[ev.lang] ?? ev.text, ev.lang);
      }
      if (ev.type === "mode") setMode(ev.mode);
      if (ev.type === "language" && ev.switched) setSwitchMsg(t(langRef.current, modeRef.current === "manual" ? "switchedListen" : "switched", { lang: langName(ev.active) }));
      if (ev.type === "done") { setShowReview(true); }
    };
    sock.onclose = () => { if (ws.current === sock) ws.current = null; };
  }, [openAudio, say]);

  const start = () => {
    if (!auth.token || !user) { setShowLogin(true); return; }
    worker.current = null;
    setDetailing(true);
  };
  const begin = async (consent: Consent) => {
    setAsking(false);
    try {
      const r = await api<{ record_id: string }>("/api/sessions", { method: "POST", json: {
        lang: convMode === "auto" ? "mr" : convMode, form_id: formId, consent,
        ...(worker.current ? { worker_values: worker.current.values, remember: worker.current.remember } : {}),
      } });
      scriptPos.current = {};
      pausedRef.current = false;
      dispatch({ type: "start", recordId: r.record_id });
      setShowReview(false);
      connect(r.record_id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) { auth.clear(); setUser(null); setShowLogin(true); }
      else dispatch({ type: "server", event: { type: "error", message: (e as Error).message } });
    }
  };

  useEffect(() => () => { stopAudio(); ws.current?.close(); }, []);
  useEffect(() => { // the browser extension signs in through this site: share an existing login, or ask for one
    if (auth.token) extension.signIn(auth.token);
    const q = new URLSearchParams(location.search);
    if (q.get("extension") !== "signin") return;
    q.delete("extension");
    history.replaceState(null, "", location.pathname + (q.size ? `?${q}` : "") + location.hash);
    if (!auth.token) { setLoginMode("login"); setShowLogin(true); }
  }, []);
  useEffect(() => { // back from "Continue with Google": swap the one-time code for the usual login
    const g = googleReturn();
    if (!g) return;
    const failed = (e: unknown) => { setLoginError(authError(lang, e)); setLoginMode("login"); setShowLogin(true); };
    if (!g.code) return failed(new ApiError(401, { code: g.error }));
    api<{ token: string; user: User }>("/api/auth/google/exchange", { method: "POST", json: { code: g.code } })
      .then((r) => { auth.save(r.token, r.user); setUser(r.user); }, failed);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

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
  const interviewing = running && s.phase !== "review";
  // Stop asks once: "Review now" marks every unanswered question for review in one step (backend), or continue.
  // Stop pauses at that very moment: speech is cut off, the mic is closed and the backend holds every new
  // question. The dialog then offers Review now (go to the review) or Continue (carry on with the same question).
  const finish = () => {
    pausedRef.current = true;
    sayGen.current++;
    stopAudio(); // mic, browser recognition, JanVaani's voice
    speakingRef.current = false;
    setSpeaking(false);
    setSilenceMsg(null);
    send({ type: "pause" });
    setShowStop(true);
  };
  const unpause = () => {
    setShowStop(false);
    pausedRef.current = false;
    send({ type: "unpause" });
    void openAudio(sttModeRef.current ?? "mock");
  };
  const reviewNow = () => { setShowStop(false); send({ type: "finish", force: true }); };
  // Resume after Stop / review: questions are still open, so continue where the interview stopped.
  const canResume = s.phase === "review" && !!s.recordId && s.progress.remaining > 0;
  const resume = () => {
    if (!s.recordId) return;
    setShowReview(false);
    pausedRef.current = false;
    const sock = ws.current;
    if (sock && sock.readyState === WebSocket.OPEN) { send({ type: "resume" }); void openAudio(sttModeRef.current ?? "mock"); }
    else { ws.current?.close(); connect(s.recordId, true); } // connection dropped meanwhile: reconnect and resume
  };
  const logout = () => {
    auth.clear(); setUser(null); stopAudio(); ws.current?.close(); dispatch({ type: "reset" });
    setShowSettings(false); setPanel(null);
  };
  const lastHeard = [...s.messages].reverse().find((m) => m.speaker === "asha" || m.speaker === "family")?.text;
  // Developer/configuration messages (API keys not set, provider fallbacks, mock mode) are not shown to users.
  const width = isSupervisor ? "max-w-6xl" : "max-w-[680px]";
  const summary = `${langName(lang)} · ${convMode === "auto" ? t(lang, "autoDetect") : langName(convMode)} · ${t(lang, mode === "manual" ? "modeManual" : "modeAuto")}`;

  if (!user) {
    return (
      <>
        <Welcome lang={lang} setLang={setLang} onLogin={(m = "login") => { setLoginMode(m); setShowLogin(true); }} />
        {showLogin && <LoginDialog lang={lang} initialMode={loginMode} initialError={loginError} onClose={() => { setShowLogin(false); setLoginError(null); }} onDone={(u) => { setUser(u); setShowLogin(false); setLoginError(null); }} />}
      </>
    );
  }

  return (
    <div className="flex min-h-dvh flex-col bg-bg text-ink md:block md:min-h-screen md:pb-32">
      <header className="sticky top-0 z-30 bg-bg/90 backdrop-blur">
        <div className={`mx-auto flex ${width} items-center gap-3 px-4 py-3 max-[359px]:gap-1 max-[359px]:px-2`}>
          <Mark />
          <div className="min-w-0 flex-1 max-[419px]:sr-only">
            <h1 className="jw-serif truncate text-xl font-bold leading-tight">JanVaani <span className="font-medium text-muted">· जनवाणी</span></h1>
            <p className="truncate text-[11px] text-muted" data-testid="form-title">{formTitle[lang] ?? formTitle.en ?? ""}</p>
          </div>
          <div className="flex-1 min-[420px]:hidden" aria-hidden="true" />
          <ThemeToggle lang={lang} />
          <button type="button" onClick={() => setShowSettings(true)} aria-label={t(lang, "settings")} title={t(lang, "settings")} data-testid="settings-open"
            className="grid h-11 w-11 shrink-0 place-items-center rounded-full border-[1.5px] border-line bg-surface text-ink hover:border-primary-soft">
            <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
            </svg>
          </button>
        </div>
        {!online && <div className={`mx-auto ${width} px-4 pb-2`}><div className="rounded-xl bg-rv px-3 py-1.5 text-center text-sm text-rv-ink" role="status">{t(lang, "offline")}</div></div>}
      </header>

      {isSupervisor ? <Supervisor lang={lang} /> : (
        <main className={`mx-auto flex w-full ${width} flex-col gap-5 px-4 pt-4`}>
          {interviewing && s.progress.total > 0 && <ProgressBar progress={s.progress} lang={lang} />}

          {[s.banners.error, s.banners.noise, silenceMsg].filter(Boolean).map((b) => (
            <div key={b} className="jw-fade rounded-2xl bg-rv px-4 py-2.5 text-sm text-rv-ink" role="alert">{b}</div>
          ))}
          {switchMsg && <div className="jw-fade rounded-2xl bg-soft px-4 py-2.5 text-sm font-semibold text-ink" role="status" data-testid="switch-banner">{switchMsg}</div>}
          {s.banners.warning && <div className="flex items-start gap-2 rounded-2xl bg-rv px-4 py-2.5 text-sm text-rv-ink"><Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />{s.banners.warning}</div>}

          {s.phase === "idle" && (
            <section className="jw-fade flex min-h-[60dvh] flex-col items-center justify-center gap-5 py-6 text-center md:min-h-[60vh]">
              <div>
                <h2 className="jw-serif text-[clamp(28px,4vw,40px)] font-medium leading-tight">{t(lang, "readyTitle")}</h2>
                <p className="mx-auto mt-2 max-w-sm text-muted">{t(lang, "readySub")}</p>
              </div>
              {forms && forms.length === 0 && <p className="rounded-2xl bg-rv px-4 py-2 text-sm text-rv-ink" role="status">{t(lang, "noForms")}</p>}
              {forms && forms.length > 0 && <FormPicker forms={forms} formId={formId} onChange={setFormId} lang={lang} />}
              <RoundButton onClick={start} testId="start" label={t(lang, "start")} icon="mic" />
              <button type="button" onClick={() => setShowSettings(true)} data-testid="settings-summary"
                className="min-h-11 rounded-full border-[1.5px] border-line px-4 text-sm text-muted hover:border-primary-soft hover:text-ink"><span className="inline-flex items-center gap-1">{summary}<Icon name="chevronDown" className="h-4 w-4" /></span></button>
            </section>
          )}

          {interviewing && (
            <section className="flex flex-col items-center gap-3 pt-2 text-center">
              <RoundButton onClick={finish} testId="stop" live label={s.phase === "connecting" ? t(lang, "connecting") : t(lang, "stop")}
                icon="stop" title={t(lang, "stopHelp")} disabled={s.phase === "connecting"} />
              {s.mode === "manual" && (s.partial || lastHeard) && (
                <p className="jw-serif max-w-xl text-[clamp(20px,2.6vw,26px)] leading-snug" lang={activeLang} data-testid="live-line" aria-live="polite">
                  “{s.partial ?? lastHeard}”
                </p>
              )}
              <small className="text-sm text-muted">{t(lang, "hearing", { lang: langName(activeLang) })}</small>
            </section>
          )}

          {s.question && interviewing && (
            <div className="jw-card jw-fade border-primary-soft p-5 shadow-sm sm:p-6" data-testid="current-question">
              <div className="jw-label text-center" data-testid="question-source">
                {s.question.source === "JanVaani" ? t(lang, "JanVaaniAsks") : s.question.source === "asha" ? t(lang, "ashaAsked") : t(lang, "currentQuestion")}
                {" · "}{s.question.labels?.[lang] ?? s.question.label} · {sectionTitles[s.question.section]?.[lang] ?? s.question.section}
              </div>
              <div className="mt-1 text-center text-xs font-semibold text-primary-dark" data-testid="ask-in">
                {convMode === "auto" ? t(lang, "autoActive", { lang: langName(activeLang) }) : t(lang, "askIn", { lang: langName(activeLang) })}
              </div>
              <div className="jw-serif mt-3 text-center text-[clamp(20px,2.6vw,26px)] font-medium leading-snug" lang={activeLang} data-testid="question-text">{s.question.texts?.[activeLang] ?? s.question.text}</div>
              {activeLang !== lang && s.question.texts?.[lang] && (
                <div className="mt-1 flex justify-center text-sm text-muted" data-testid="question-translation"><span className="inline-flex items-start gap-1"><Icon name="translation" className="mt-[3px] h-3.5 w-3.5 shrink-0" />{s.question.texts[lang]}</span></div>
              )}
              <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                {s.mode === "auto" && <button onClick={() => void say(s.question!.texts?.[activeLang] ?? s.question!.text, activeLang)} aria-label="speak" className="jw-btn jw-ghost min-h-11 text-sm text-primary-dark"><Icon name="speaker" /></button>}
                <button onClick={() => setTyping((v) => !v)} aria-expanded={typing} className="jw-btn jw-ghost min-h-11 text-sm"><Icon name="keyboard" />{t(lang, "typeInstead")}</button>
                <button onClick={() => skip(s.question!.field_id)} className="jw-btn jw-ghost min-h-11 text-sm">{t(lang, "skip")}<Icon name="chevronRight" className="h-4 w-4" /></button>
              </div>
              {s.hint && s.hint.field_id === s.question.field_id && (
                <div className="mt-4 rounded-2xl bg-rv p-4 text-rv-ink" data-testid="hint" role="status">
                  <div className="flex items-center gap-1.5 text-sm font-bold"><Icon name="alert" className="h-4 w-4" />{t(lang, "hintTitle")}</div>
                  <div className="text-sm">{s.hint.texts?.[lang] ?? s.hint.text}</div>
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
                <div className="mt-4">
                  {micDenied && <p className="mb-2 text-sm font-semibold text-bad-ink">{t(lang, "micDenied")}</p>}
                  <AnswerInput key={s.question.field_id} fieldType={s.question.field_type} options={s.question.options} lang={lang}
                    onSubmit={(v) => send({ type: "manual", field_id: s.question!.field_id, value: v })} />
                </div>
              )}
            </div>
          )}

          {s.hint && interviewing && s.hint.field_id !== s.question?.field_id && (
            // A quiet re-ask (Listen mode) for a question that is not the open one, e.g. a missing answer after Stop.
            <div className="jw-fade rounded-2xl bg-rv p-4 text-rv-ink" data-testid="hint" role="status">
              <div className="flex items-center gap-1.5 text-sm font-bold"><Icon name="alert" className="h-4 w-4" />{t(lang, "hintTitle")}</div>
              <div className="text-sm">{s.hint.texts?.[lang] ?? s.hint.text}</div>
              {(s.hint.type === "manual_entry" ? s.hint.question?.options : s.hint.options)?.length ? (
                <div className="mt-2"><AnswerInput fieldType="choice" options={(s.hint.type === "manual_entry" ? s.hint.question?.options : s.hint.options) ?? []} lang={lang}
                  onSubmit={(v) => send({ type: "manual", field_id: s.hint!.field_id, value: v })} /></div>
              ) : s.hint.type === "manual_entry" && s.hint.question ? (
                <div className="mt-2"><AnswerInput fieldType={s.hint.question.field_type} options={[]} lang={lang}
                  onSubmit={(v) => send({ type: "manual", field_id: s.hint!.field_id, value: v })} /></div>
              ) : null}
              <button onClick={() => { skip(s.hint!.field_id); dispatch({ type: "clearHint" }); }} data-testid="hint-skip"
                className="jw-btn jw-ghost mt-3 min-h-11 text-sm">{t(lang, "skip")} ›</button>
            </div>
          )}

          {s.mode === "manual" && !s.question && running && !["review", "submitted", "connecting"].includes(s.phase) && (
            <div className="jw-card jw-fade p-5" data-testid="awaiting">
              <div className="flex items-center gap-2 text-sm font-semibold">
                <span className="relative flex h-3 w-3"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary-soft opacity-75" /><span className="relative inline-flex h-3 w-3 rounded-full bg-primary" /></span>
                {t(lang, "waitingAsha")}
              </div>
              {s.unrecognised && (
                <div className="mt-3 rounded-2xl bg-rv p-3 text-rv-ink" data-testid="unrecognised">
                  <div className="text-sm font-bold">{t(lang, "whichQuestion")}</div>
                  <div className="text-xs italic">“{s.unrecognised.text}”</div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {s.unrecognised.candidates.map((c) => (
                      <button key={c.field_id} onClick={() => askThis(c.field_id)} className="jw-btn jw-ghost min-h-11 text-sm text-ink">{c.labels[lang] ?? c.field_id}</button>
                    ))}
                  </div>
                </div>
              )}
              {s.awaiting?.suggested && (
                <div className="mt-3">
                  <div className="jw-label">{t(lang, "suggestedNext")} · {s.awaiting.suggested.labels[lang]}</div>
                  <div className="jw-serif mt-1 text-lg leading-snug" lang={activeLang} data-testid="suggested-text">{s.awaiting.suggested.texts?.[activeLang]}</div>
                  {activeLang !== lang && <div className="inline-flex items-start gap-1 text-sm text-muted"><Icon name="translation" className="mt-[3px] h-3.5 w-3.5 shrink-0" />{s.awaiting.suggested.texts?.[lang]}</div>}
                </div>
              )}
              {s.awaiting && (
                <RemainingQuestions remaining={s.awaiting.remaining} sections={s.awaiting.sections} sectionTitles={sectionTitles}
                  lang={lang} onPick={askThis} />
              )}
            </div>
          )}

          {s.mock && interviewing && (
            <Collapsible title={t(lang, "demoTools")} testId="demo-tools" defaultOpen>
              <MockPanel fixtures={fixtures} fieldId={s.mode === "manual" ? s.question?.field_id ?? null : s.reask?.field_id ?? s.question?.field_id ?? null}
                lang={lang} convLang={activeLang}
                ashaLines={s.mode === "manual" ? ashaLines(s.question?.field_id ?? s.awaiting?.suggested?.field_id) : undefined}
                onSay={(text) => send({ type: "utterance", text })} autoplay={autoplay} setAutoplay={setAutoplay} disabled={!running} />
            </Collapsible>
          )}

          {s.phase === "review" && (
            <section className="jw-fade flex min-h-[50dvh] flex-col items-center justify-center gap-4 text-center md:min-h-[50vh]">
              <Tick paused={canResume} />
              <h2 className="jw-serif text-[clamp(26px,3.6vw,36px)] font-medium" data-testid="finished-title">{t(lang, canResume ? "pausedTitle" : "finishedTitle")}</h2>
              {s.progress.total > 0 && <p className="text-muted">{progressText(s.progress, t(lang, "progress"))}</p>}
              {canResume && <p className="max-w-md text-sm text-muted">{t(lang, "pausedHelp")}</p>}
              <div className="flex flex-wrap justify-center gap-3">
                {canResume && (
                  <button onClick={resume} data-testid="resume-interview" className="jw-btn jw-outline min-h-14 rounded-2xl px-8 text-[17px]">
                    <Icon name="play" />
                    {t(lang, "resume")}
                  </button>
                )}
                <button onClick={() => setShowReview(true)} data-testid="open-review" className="jw-btn jw-primary min-h-14 rounded-2xl px-10 text-[17px]">{t(lang, "review")}</button>
              </div>
            </section>
          )}

          {s.phase === "submitted" && (
            <section className="jw-fade flex min-h-[60dvh] flex-col items-center justify-center gap-4 text-center md:min-h-[60vh]" data-testid="saved">
              <Tick />
              <h2 className="jw-serif text-[clamp(28px,4vw,40px)] font-medium">{t(lang, "savedTitle")}</h2>
              {s.progress.total > 0 && <p className="text-muted">{progressText(s.progress, t(lang, "progress"))}</p>}
              <button onClick={() => dispatch({ type: "reset" })} data-testid="start-next" className="jw-btn jw-primary min-h-14 rounded-2xl px-10 text-[17px]">{t(lang, "startNext")}</button>
              <button onClick={logout} className="min-h-11 text-sm text-ink underline underline-offset-4">{t(lang, "logout")}</button>
            </section>
          )}
        </main>
      )}

      {!isSupervisor && s.recordId && s.phase !== "submitted" && (
        <nav className="sticky inset-x-0 bottom-0 z-20 mt-auto flex justify-center gap-3 bg-gradient-to-t from-bg via-bg/95 to-transparent px-4 pt-8 pb-[max(1rem,env(safe-area-inset-bottom))] md:fixed" aria-label={t(lang, "conversation") + " / " + t(lang, "form")}>
          <button type="button" onClick={() => setPanel("conv")} aria-expanded={panel === "conv"} data-testid="conversation-panel-toggle"
            className="jw-btn jw-ghost min-h-12 rounded-full px-5 shadow-sm">
            {t(lang, "conversation")}
            {s.messages.length > 0 && <span className="jw-tag bg-line text-ink">{s.messages.length}</span>}
          </button>
          <button type="button" onClick={() => setPanel("form")} aria-expanded={panel === "form"} data-testid="form-panel-toggle"
            className="jw-btn jw-ghost min-h-12 rounded-full px-5 shadow-sm">{t(lang, "form")}</button>
        </nav>
      )}

      {panel === "conv" && (
        <Panel label={t(lang, "conversation")} onClose={() => setPanel(null)} variant="drawer" width="sm:max-w-[560px]" testId="conversation-panel">
          <PanelHeader title={t(lang, "conversation")} onClose={() => setPanel(null)} closeLabel={t(lang, "close")} />
          <Conversation messages={s.messages} partial={s.partial} lang={lang} fieldLabels={fieldLabels} onRelabel={relabel} className="min-h-[50vh] flex-1 sm:min-h-0" />
          {s.phase === "review" && (
            <div className="border-t-[1.5px] border-line p-4">
              <button onClick={() => { setPanel(null); setShowReview(true); }} className="jw-btn jw-primary min-h-12 w-full">{t(lang, "review")}</button>
            </div>
          )}
        </Panel>
      )}

      {panel === "form" && (
        <Panel label={t(lang, "formPreview")} onClose={() => setPanel(null)} variant="drawer" width="sm:max-w-[min(880px,94vw)]" testId="form-panel">
          <PanelHeader title={t(lang, "formPreview")} onClose={() => setPanel(null)} closeLabel={t(lang, "close")}
            extra={pdfSrc && <a href={pdfSrc} target="_blank" rel="noreferrer" className="jw-btn min-h-11 px-3 text-sm text-primary-dark underline-offset-4 hover:underline">{t(lang, "open")}<Icon name="external" className="h-4 w-4" /></a>} />
          <div className="flex min-h-0 flex-1 flex-col p-3">
            {pdfSrc && !inlinePdf && s.recordId ? <FormPages recordId={s.recordId} version={s.pdfVersion} lang={lang} />
              : pdfSrc ? <iframe title={`${formTitle.en ?? "Form"} PDF preview`} src={pdfSrc} className="h-[70vh] w-full flex-1 rounded-xl border-[1.5px] border-line bg-white sm:h-auto" />
              : <div className="flex h-40 items-center justify-center rounded-xl border-[1.5px] border-dashed border-line text-sm text-muted">{t(lang, "noPdf")}</div>}
          </div>
        </Panel>
      )}

      {showStop && running && s.phase !== "review" && (
        <StopDialog lang={lang} remaining={s.progress.remaining} onReviewNow={reviewNow} onContinue={unpause} />
      )}

      {detailing && (
        <WorkerDetails lang={lang} formId={formId} onCancel={() => setDetailing(false)}
          onDone={(v) => { worker.current = v; setDetailing(false); setAsking(true); }} />
      )}

      {asking && (
        <ConsentDialog lang={convMode === "auto" ? lang : convMode} onAgree={(c) => void begin(c)} onCancel={() => setAsking(false)} />
      )}

      {showSettings && (
        <Settings lang={lang} setLang={setLang} convMode={convMode} onConvMode={changeConvMode} mode={mode} onMode={changeMode}
          running={running} activeLang={activeLang} user={user} onLogout={logout} onClose={() => setShowSettings(false)} />
      )}

      <ReaskDialog reask={s.reask} manual={s.manual} question={s.question} lang={lang} speaking={speaking}
        onSpeak={(text, l) => void say(text, l)} onSkip={(fid) => { skip(fid); dispatch({ type: "closeReask" }); dispatch({ type: "closeManual" }); }}
        onManual={(fid, v) => send({ type: "manual", field_id: fid, value: v })}>
        {s.mock && s.reask ? <MockPanel fixtures={fixtures} fieldId={s.reask.field_id} lang={lang} convLang={activeLang} onSay={(text) => send({ type: "utterance", text })}
          autoplay={autoplay} setAutoplay={setAutoplay} disabled={false} /> : null}
      </ReaskDialog>

      {showReview && s.recordId && (
        <ReviewModal recordId={s.recordId} lang={lang} onClose={() => setShowReview(false)} onResume={canResume ? resume : undefined}
          onPdf={() => dispatch({ type: "server", event: { type: "pdf_updated" } })}
          onSubmitted={() => { dispatch({ type: "submitted" }); stopAudio(); ws.current?.close(); }}
          onDownloaded={() => { setShowReview(false); setPanel(null); dispatch({ type: "reset" }); }} />
      )}
      {showLogin && <LoginDialog lang={lang} initialMode={loginMode} initialError={loginError} onClose={() => { setShowLogin(false); setLoginError(null); }} onDone={(u) => { setUser(u); setShowLogin(false); setLoginError(null); }} />}
    </div>
  );
}

/** The one big round action: Start (idle) or a pulsing Stop (during an interview). */
function RoundButton({ onClick, label, icon, testId, live = false, title, disabled = false }: {
  onClick: () => void; label: string; icon: "mic" | "stop"; testId: string; live?: boolean; title?: string; disabled?: boolean;
}) {
  return (
    <button type="button" onClick={onClick} data-testid={testId} title={title} aria-label={title ? `${label}: ${title}` : label} disabled={disabled}
      className={`jw-ring flex h-[124px] w-[124px] shrink-0 flex-col items-center justify-center gap-1.5 rounded-full bg-primary px-2 font-semibold text-on-primary transition hover:bg-primary-dark active:scale-95 disabled:opacity-70 ${live ? "jw-live" : ""}`}>
      <Icon name={icon} className={icon === "mic" ? "h-[30px] w-[30px]" : "h-[26px] w-[26px]"} />
      <span className="max-w-full text-sm leading-tight">{label}</span>
    </button>
  );
}

function Tick({ paused = false }: { paused?: boolean }) {
  return <div className="grid h-[84px] w-[84px] place-items-center rounded-full bg-primary text-on-primary" aria-hidden="true"><Icon name={paused ? "pause" : "check"} className="h-10 w-10" /></div>;
}
