import type { User } from "../lib/api";
import { LANGS, langName, t, type Lang } from "../lib/i18n";
import type { ConvMode, InterviewMode } from "../lib/sessionMachine";
import { useInstallable } from "../lib/device";
import { Collapsible } from "./Collapsible";
import { Icon } from "./icons";
import { MyDetails } from "./MyDetails";
import { Panel, PanelHeader } from "./Panel";

/** Screen / conversation language, interview mode, disclaimer and Log out. Drives the same handlers the header used to. */
export function Settings({ lang, setLang, convMode, onConvMode, mode, onMode, running, activeLang, user, onLogout, onClose }: {
  lang: Lang; setLang: (l: Lang) => void; convMode: ConvMode; onConvMode: (m: ConvMode) => void;
  mode: InterviewMode; onMode: (m: InterviewMode) => void; running: boolean; activeLang: Lang;
  user: User | null; onLogout: () => void; onClose: () => void;
}) {
  const isSupervisor = user?.role === "supervisor";
  const [canInstall, install] = useInstallable();
  return (
    <Panel label={t(lang, "settings")} onClose={onClose} variant="drawer" width="sm:max-w-[460px]" testId="settings-panel">
      <PanelHeader title={t(lang, "settings")} onClose={onClose} closeLabel={t(lang, "close")}
        className="max-md:shrink-0 max-md:pt-[calc(1.25rem+env(safe-area-inset-top))]" />
      <div className="flex flex-col gap-5 overflow-y-auto px-5 py-5">
        <label className="flex flex-col gap-1.5">
          <span className="jw-label">{t(lang, "screenLang")}</span>
          <select aria-label="screen language" data-testid="screen-lang" value={lang} onChange={(e) => setLang(e.target.value as Lang)} className="jw-input">
            {LANGS.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
          </select>
        </label>
        {!isSupervisor && (
          <>
            <label className="flex flex-col gap-1.5">
              <span className="jw-label">{t(lang, "convLang")}</span>
              <select aria-label="conversation language" data-testid="conv-lang" value={convMode} onChange={(e) => onConvMode(e.target.value as ConvMode)} className="jw-input">
                <option value="auto">{t(lang, "autoDetect")}{convMode === "auto" && running ? ` · ${langName(activeLang)}` : ""}</option>
                {LANGS.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
              </select>
            </label>
            <p className="-mt-3 text-xs text-muted">{t(lang, "langHelp")}</p>
            <div className="flex flex-col gap-1.5">
              <span className="jw-label">{t(lang, "mode")}</span>
              <div className="grid grid-cols-2 gap-1 rounded-2xl border-[1.5px] border-line bg-surface p-1" role="radiogroup" aria-label={t(lang, "mode")} data-testid="mode-select">
                {(["manual", "auto"] as InterviewMode[]).map((m) => (
                  <button key={m} type="button" role="radio" aria-checked={mode === m} data-testid={`mode-${m}`} onClick={() => onMode(m)}
                    className={`min-h-12 rounded-xl px-3 text-sm font-semibold transition-colors ${mode === m ? "bg-primary text-on-primary" : "text-ink hover:bg-bg"}`}>
                    {t(lang, m === "manual" ? "modeManual" : "modeAuto")}
                  </button>
                ))}
              </div>
              <p className="text-center text-[13px] text-muted">{t(lang, mode === "manual" ? "modeManualHelp" : "modeAutoHelp")}</p>
            </div>
          </>
        )}
        {user && !isSupervisor && (
          <Collapsible title={t(lang, "myDetails")} testId="my-details-section">
            <MyDetails lang={lang} />
          </Collapsible>
        )}
        {user && (
          <div className="flex items-center justify-between gap-3 rounded-2xl border-[1.5px] border-line px-4 py-2">
            <span className="min-w-0 truncate text-sm text-muted">{user.full_name}</span>
            <button type="button" onClick={onLogout} data-testid="logout" className="jw-btn jw-outline min-h-11 text-sm">{t(lang, "logout")}</button>
          </div>
        )}
        {canInstall && (
          <button type="button" onClick={() => void install()} data-testid="install-app" className="jw-btn jw-outline min-h-12 gap-2"><Icon name="export" />{t(lang, "installApp")}</button>
        )}
        <Collapsible title={t(lang, "installExt")} testId="install-extension">
          <p className="text-sm text-muted">{t(lang, "installExtHelp")}</p>
          <a href="/janvaani-extension.zip" download data-testid="install-extension-download" className="jw-btn jw-outline mt-3 min-h-12 w-full gap-2">
            <Icon name="export" />{t(lang, "installExtDownload")}
          </a>
          <ol className="mt-3 list-decimal space-y-1.5 pl-5 text-sm text-ink">
            <li>{t(lang, "installExtStep1")}</li>
            <li>{t(lang, "installExtStep2")}</li>
            <li>{t(lang, "installExtStep3")}</li>
            <li>{t(lang, "installExtStep4")}</li>
          </ol>
        </Collapsible>
        <p className="text-center text-xs text-muted">{t(lang, "disclaimer")}</p>
      </div>
    </Panel>
  );
}
