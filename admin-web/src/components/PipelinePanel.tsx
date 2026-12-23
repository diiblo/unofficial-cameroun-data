import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowDown, Check, Clipboard, Download, Loader2, Pause, Play, RefreshCw, RotateCcw, Search, Square } from "lucide-react";
import { api } from "../lib/api";
import { formatDuration, progressWidth } from "../lib/helpers";
import type { PipelineAction, PipelineLogLevel, PipelineLogsResponse, PipelineLogStage, PipelineStage, PipelineStatus } from "../lib/types";

const EMPTY_LOGS: PipelineLogsResponse = { logs: [], counts: { all: 0, info: 0, ok: 0, warn: 0, error: 0 }, retention_note: "" };
const statusLabels = { RUNNING: "EN COURS", PAUSED: "EN PAUSE", STOPPING: "ARRÊT…", COMPLETED: "TERMINÉ", IDLE: "PRÊT", ERROR: "ERREUR" } as const;
const stageSteps: Array<{ stage: Exclude<PipelineStage, "IDLE">; label: string; key: "extract" | "validate" | "embed" | "match" | "export" }> = [
  { stage: "EXTRACT", label: "Extraction", key: "extract" }, { stage: "VALIDATE", label: "Validation Géo", key: "validate" },
  { stage: "EMBED", label: "Embeddings", key: "embed" }, { stage: "MATCH", label: "Rapprochement", key: "match" },
  { stage: "EXPORT", label: "Publication carte", key: "export" },
];
const levels: Array<["ALL" | PipelineLogLevel, string]> = [["ALL", "Tous"], ["INFO", "INFO"], ["OK", "OK"], ["WARN", "WARN"], ["ERROR", "ERROR"]];
const stages: Array<"ALL" | PipelineLogStage> = ["ALL", "EXTRACT", "VALIDATE", "EMBED", "MATCH", "EXPORT", "OLLAMA", "SYSTEM"];

interface Props { status: PipelineStatus; onStatus: (status: PipelineStatus) => void; onError: (message: string) => void }

export function PipelinePanel({ status, onStatus, onError }: Props) {
  const [logs, setLogs] = useState(EMPTY_LOGS);
  const [level, setLevel] = useState<"ALL" | PipelineLogLevel>("ALL");
  const [stage, setStage] = useState<"ALL" | PipelineLogStage>("ALL");
  const [search, setSearch] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const [acting, setActing] = useState(false);
  const [copied, setCopied] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [liveElapsed, setLiveElapsed] = useState(status.elapsed_seconds);
  const viewport = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setLiveElapsed(status.elapsed_seconds);
    if (status.state !== "RUNNING" && status.state !== "STOPPING") return;
    let timer: number;
    const tick = () => { setLiveElapsed((prev) => prev + 1); timer = window.setTimeout(tick, 1000); };
    timer = window.setTimeout(tick, 1000);
    return () => window.clearTimeout(timer);
  }, [status.elapsed_seconds, status.state]);

  const loadLogs = useCallback(async (signal?: AbortSignal) => {
    try { setLogs(await api.pipelineLogs({ level, stage, q: search, limit: 200 }, signal)); }
    catch (error) { if (!signal?.aborted) onError((error as Error).message); }
  }, [level, onError, search, stage]);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    const poll = async () => {
      controller = new AbortController();
      await loadLogs(controller.signal);
      if (!cancelled) timer = window.setTimeout(poll, 2500);
    };
    void poll();
    return () => { cancelled = true; controller?.abort(); if (timer) window.clearTimeout(timer); };
  }, [loadLogs]);
  useEffect(() => {
    const el = viewport.current;
    if (autoScroll && el) el.scrollTop = el.scrollHeight;
  }, [autoScroll, logs.logs]);

  const handleLogScroll = () => {
    const el = viewport.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 32;
    if (!atBottom && autoScroll) setAutoScroll(false);
    else if (atBottom && !autoScroll) setAutoScroll(true);
  };
  const jumpToLatest = () => {
    setAutoScroll(true);
    const el = viewport.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  };

  const act = async (body: PipelineAction) => {
    setActing(true);
    try { const result = await api.pipelineAction(body); onStatus(result.pipeline); }
    catch (error) { onError((error as Error).message); }
    finally { setActing(false); }
  };
  const clearLogs = async () => {
    setClearing(true);
    try { await api.clearPipelineLogs(); await loadLogs(); setConfirmClear(false); }
    catch (error) { onError((error as Error).message); }
    finally { setClearing(false); }
  };
  const copyCommand = async () => {
    try { await navigator.clipboard.writeText("./start.sh"); setCopied(true); window.setTimeout(() => setCopied(false), 1600); }
    catch { onError("Impossible de copier la commande"); }
  };

  const batchTotal = status.batch.target || Math.max(status.batch.processed + status.batch.remaining, 1);
  const started = status.started_at ? new Date(status.started_at).toLocaleTimeString("fr-FR") : "—";
  const running = status.state === "RUNNING";
  const working = running || status.state === "STOPPING";
  const activeRun = ["RUNNING", "PAUSED", "STOPPING"].includes(status.state);
  const canRestartNew = status.state === "PAUSED";
  const primaryButton = running
    ? <button className="warning" disabled={acting} onClick={() => void act({ action: "pause" })}><Pause size={12}/> Mettre en pause</button>
    : status.state === "PAUSED"
      ? <button className="primary" disabled={acting} onClick={() => void act({ action: "continue" })}><Play size={12}/> Reprendre ({status.batch.processed}/{status.batch.target || "∞"})</button>
      : status.state === "STOPPING"
        ? <button disabled><Loader2 size={12} className="spin"/> Arrêt en cours…</button>
        : <button className="primary" disabled={acting} onClick={() => void act({ action: "play" })}><Play size={12}/> Lancer ({status.batch_size || "Continu"})</button>;
  return <main className="pipeline-page">
    <section className="pipeline-card hero-card">
      <div className="pipeline-hero-head">
        <div><div className="pipeline-eyebrow">PILOTAGE TRAITEMENT IA</div><h2>Run #{status.run_id ?? "prêt"} — {status.model_id} · {status.prompt_version}</h2></div>
        <div className="hero-controls">
          <div className="telemetry">
            <span role="status" aria-live="polite" className={`pipeline-status state-${status.state.toLowerCase()}`}>{working ? <Loader2 size={12} className="spin"/> : <i/>}{statusLabels[status.state]}{status.current_stage !== "IDLE" && ` · ${status.current_stage}`}</span>
            {status.system.cpu_percent !== null && <span>CPU {status.system.cpu_percent}%</span>}
            {status.system.ram_used_gb !== null && status.system.ram_total_gb !== null && <span>RAM {status.system.ram_used_gb} / {status.system.ram_total_gb} Go</span>}
          </div>
          <div className="batch-config" role="group" aria-labelledby="batch-label" title={activeRun ? "Modifiable à l'arrêt" : undefined}>
            <span id="batch-label">Taille du lot</span>
            <div>{[25, 50, 100, 250, 0].map((size) => <button key={size} aria-pressed={status.batch_size === size} disabled={acting || activeRun} onClick={() => void act({ action: "config", batch_size: size })}>{size || "Continu"}</button>)}</div>
          </div>
          <label className="switch-field"><span>Auto-publication carte</span><button role="switch" aria-label="Auto-publication carte" aria-checked={status.auto_publish} disabled={acting} onClick={() => void act({ action: "config", auto_publish: !status.auto_publish })}><i/><b>{status.auto_publish ? "OUI" : "NON"}</b></button></label>
        </div>
      </div>
      <div className="pipeline-controls">
        {primaryButton}
        {["RUNNING", "PAUSED"].includes(status.state) && <button className="danger" disabled={acting} onClick={() => void act({ action: "stop" })}><Square size={11}/> Arrêter</button>}
        {canRestartNew && <button disabled={acting} onClick={() => void act({ action: "renew" })}><RotateCcw size={12}/> Nouveau lot</button>}
        {status.corpus.failed_jobs > 0 && <button className="danger" disabled={acting || running || status.state === "STOPPING"} onClick={() => void act({ action: "retry_failed" })}><RefreshCw size={11}/> Relancer {status.corpus.failed_jobs} échecs</button>}
        <span className="timing">Démarré {started} · Écoulé {formatDuration(liveElapsed)} · Restant ~{formatDuration(status.eta_seconds)}</span>
      </div>
      <div className="progress-header"><span>Progression du lot : {status.batch.processed.toLocaleString("fr-FR")} / {(status.batch.target || (status.batch.processed + status.batch.remaining)) ? (status.batch.target || (status.batch.processed + status.batch.remaining)).toLocaleString("fr-FR") : "∞"} messages traités</span><strong>{status.batch.percent.toLocaleString("fr-FR")} %</strong></div>
      <div className={`segmented-progress ${working ? "running" : ""}`} aria-label={`${status.batch.percent}% du lot traité`}><i className="published" style={{ width: `${progressWidth(status.batch.published, batchTotal)}%` }}/><i className="ignored" style={{ width: `${progressWidth(status.batch.ignored, batchTotal)}%` }}/><i className="failed" style={{ width: `${progressWidth(status.batch.failed, batchTotal)}%` }}/></div>
      <div className="progress-legend"><span><i className="published"/> {status.batch.published} publiés</span><span><i className="ignored"/> {status.batch.ignored} ignorés</span><span><i className="failed"/> {status.batch.failed} échecs</span><span><i/> {status.batch.remaining} restants</span>{status.active_message_id !== null && <b className="active-msg">{working && <Loader2 size={11} className="spin"/>} Actif : msg #{status.active_message_id}</b>}</div>
      <div className="pipeline-stepper">{(() => {
        const activeIdx = working ? stageSteps.findIndex((s) => s.stage === status.current_stage) : -1;
        return stageSteps.map((step, index) => {
          const metric = status.stages[step.key]; const count = "done" in metric ? metric.done : metric.published;
          const detail = "p50_s" in metric ? `p50 ${metric.p50_s === null ? "—" : `${metric.p50_s}s`}` : `Δ=${metric.delta ?? "—"}`;
          const stepState = activeIdx !== -1
            ? (index === activeIdx
                ? "active"
                : index < activeIdx && count > 0
                  ? (step.stage === "EXTRACT" && status.batch.failed > 0 ? "warn" : "done")
                  : "")
            : (step.stage === "EXTRACT" && count > 0 && status.batch.failed > 0
                ? "warn"
                : count > 0
                  ? "done"
                  : "");
          return <div key={step.stage} className={stepState}><strong>{index + 1}. {step.label} {stepState === "active" && <Loader2 size={11} className="spin"/>}{stepState === "done" && <Check size={11}/>}{stepState === "warn" && <AlertTriangle size={11}/>}</strong><span>{count} · {detail}</span></div>;
        });
      })()}</div>
    </section>

    <div className="pipeline-lower">
      <div className="pipeline-left">
        <section className="pipeline-card corpus-card"><div className="section-label">PROGRESSION GLOBALE DU CORPUS</div><div className="corpus-total"><strong>{status.corpus.processed_messages.toLocaleString("fr-FR")} / {status.corpus.total_messages.toLocaleString("fr-FR")} messages{(status.corpus.pending_messages ?? 0) > 0 ? ` (${(status.corpus.pending_messages ?? 0).toLocaleString("fr-FR")} en attente)` : ""}</strong><b>{status.corpus.percent.toLocaleString("fr-FR")} %</b></div><div className="global-progress"><i style={{ width: `${status.corpus.percent}%` }}/></div><div className="kpi-grid"><Kpi value={status.corpus.published_events} label="Publiés"/><Kpi value={status.corpus.geolocated_events} label="Géolocalisés"/><Kpi value={status.corpus.sans_gps_events} label="Sans GPS" tone="amber"/><Kpi value={status.corpus.failed_jobs} label="Échecs" tone="red"/></div></section>
        <section className="pipeline-card services-card"><div className="section-label">LANCEMENT AUTONOME & SERVICES</div><Health label="PostgreSQL + PostGIS" ok={status.system.db_ok} detail={status.system.db_latency_ms === null ? "—" : `${status.system.db_latency_ms} ms`}/><Health label="Ollama" ok={status.system.ollama_ok} detail={status.system.ollama_ok ? "OK" : "Indisponible"}/><Health label="Portail Public :8080" ok={status.system.web_ok} detail={status.system.web_ok ? "200 OK" : "Indisponible"}/><div className="command-strip"><code>$ ./start.sh · ./status.sh · ./stop.sh</code><button onClick={() => void copyCommand()}><Clipboard size={11}/>{copied ? "Copié" : "Copier"}</button></div></section>
      </div>
      <section className="pipeline-card logs-card">
        <div className="logs-head">
          <div><div className="section-label">OBSERVABILITÉ & LOGS STRUCTURÉS</div><h2>Flux de logs en direct</h2></div>
          <div className="log-actions">
            <span role="status" className="live-badge"><i/> EN DIRECT</span>
            <button aria-pressed={autoScroll} onClick={() => setAutoScroll((value) => !value)}>Défilement auto {autoScroll ? "OUI" : "NON"}</button>
            <a href="/api/pipeline/logs/export" download><Download size={12}/> Exporter .jsonl</a>
            {confirmClear ? <span className="clear-confirm"><button disabled={clearing} onClick={() => void clearLogs()}>{clearing ? "Effacement…" : "Confirmer ?"}</button><button disabled={clearing} onClick={() => setConfirmClear(false)}>Annuler</button></span> : <button onClick={() => setConfirmClear(true)}>Effacer</button>}
          </div>
        </div>
        <div className="log-filters"><div>{levels.map(([value, label]) => <button key={value} className={`level-${value.toLowerCase()}`} aria-pressed={level === value} onClick={() => setLevel(value)}>{label} {logs.counts[value.toLowerCase() as keyof typeof logs.counts]}</button>)}</div><select aria-label="Filtrer les logs par étape" value={stage} onChange={(event) => setStage(event.target.value as typeof stage)}>{stages.map((value) => <option key={value} value={value}>{value === "ALL" ? "Étape · Toutes" : value}</option>)}</select><label><Search size={12}/><input aria-label="Rechercher dans les logs" placeholder="Filtrer #msg, ville, code erreur…" value={search} onChange={(event) => setSearch(event.target.value)}/></label></div>
        <div className="log-viewport-wrap">
          <div className="log-viewport" ref={viewport} onScroll={handleLogScroll}>{logs.logs.length === 0 && <div className="log-empty">Aucune ligne de log.</div>}{logs.logs.map((entry) => <div className={`log-row log-${entry.level.toLowerCase()}`} key={entry.id}><time dateTime={entry.iso}>{entry.ts}</time><b>{entry.level}</b><span>{entry.stage}</span><code>{entry.text}</code>{entry.level === "ERROR" && entry.retryable && (entry.job_id !== null || entry.message_id !== null) && <button onClick={() => void act({ action: "retry_job", ...(entry.job_id !== null ? { job_id: entry.job_id } : { message_id: entry.message_id! }) })}><RefreshCw size={10}/> Relancer</button>}</div>)}</div>
          {!autoScroll && logs.logs.length > 0 && <button className="jump-live" onClick={jumpToLatest}><ArrowDown size={11}/> Revenir en direct</button>}
        </div>
        <footer>{logs.logs.length} lignes · {logs.retention_note}</footer>
      </section>
    </div>
    {status.last_error && <div className="pipeline-last-error">Dernière erreur : {status.last_error}</div>}
  </main>;
}

function Kpi({ value, label, tone }: { value: number; label: string; tone?: "amber" | "red" }) { return <div className={`kpi ${value > 0 ? tone ?? "" : ""}`}><span>{label}</span><strong>{value.toLocaleString("fr-FR")}</strong></div>; }
function Health({ label, ok, detail }: { label: string; ok: boolean; detail: string }) { return <div className="health-row"><span className={ok ? "ok" : "bad"}><i/> {label}</span><b>{detail}</b></div>; }
