import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, Check, ChevronRight, ExternalLink, LockKeyhole, MapPin, Moon, RefreshCw, Search, ShieldCheck, Sun, X } from "lucide-react";
import { api } from "./lib/api";
import { PipelinePanel } from "./components/PipelinePanel";
import { contextLabel, formatDate, isFieldsDirty, parseNullableImpact, taxonomyLabel } from "./lib/helpers";
import type { Detail, EventFields, ListItem, Meta, PipelineStatus, Tab } from "./lib/types";

type Theme = "dark" | "light";
type Decision = "CREATE_EVENT" | "LINK_EXISTING" | "UPDATE_EVENT";
type ImpactKey = "death_count" | "injured_count" | "kidnapped_count" | "missing_count" | "displaced_count" | "arrested_count" | "rescued_count";
const PAGE_SIZE = 50;
const impacts: Array<[ImpactKey, string]> = [["death_count", "Décès"], ["injured_count", "Blessés"], ["kidnapped_count", "Kidnappés"], ["missing_count", "Disparus"], ["displaced_count", "Déplacés"], ["arrested_count", "Interpellés"], ["rescued_count", "Secourus"]];
const locationPrecisions = [["EXACT", "Exacte"], ["NEIGHBORHOOD", "Quartier"], ["CITY", "Ville"], ["REGION", "Région"], ["UNKNOWN", "Non précisée"]];
const temporalPrecisions = [["EXACT", "Exacte"], ["DAY", "Jour"], ["APPROX", "Approximative"], ["UNKNOWN", "Non précisée"]];

function initialTheme(): Theme { return localStorage.getItem("cameroon-admin-theme") === "light" ? "light" : "dark"; }
function telegramHandle(meta: Meta): string { return (meta.public_channel_username ?? localStorage.getItem("cameroon-dataviz-telegram-channel") ?? "").replace(/^@/, ""); }
function sameItem(left: ListItem | null, right: Pick<ListItem, "id" | "kind">): boolean { return left?.id === right.id && left.kind === right.kind; }

export default function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [tab, setTab] = useState<Tab>("pending");
  const [query, setQuery] = useState("");
  const [region, setRegion] = useState("");
  const [eventType, setEventType] = useState("");
  const [geoIssue, setGeoIssue] = useState(false);
  const [items, setItems] = useState<ListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [selected, setSelected] = useState<ListItem | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const workspaceRef = useRef<HTMLElement>(null);
  const backToQueueRef = useRef<HTMLButtonElement>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailRetry, setDetailRetry] = useState(0);
  const [dirty, setDirty] = useState(false);
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [needsPublish, setNeedsPublish] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pipelineStatus, setPipelineStatus] = useState<PipelineStatus | null>(null);

  const notify = useCallback((message: string) => { setToast(message); window.setTimeout(() => setToast(null), 4200); }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem("cameroon-admin-theme", theme); }, [theme]);
  useEffect(() => {
    api.meta().then((nextMeta) => {
      setMeta(nextMeta);
      if (nextMeta.counts.pending === 0 && nextMeta.counts.published > 0) setTab("published");
    }).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    const refresh = async () => {
      controller = new AbortController();
      try { const next = await api.pipelineStatus(controller.signal); if (!cancelled) setPipelineStatus(next); }
      catch (e) { if (!cancelled && tab === "pipeline") setError((e as Error).message); }
      finally { if (!cancelled) timer = window.setTimeout(refresh, tab === "pipeline" ? 2500 : 8000); }
    };
    void refresh();
    return () => { cancelled = true; controller?.abort(); if (timer) window.clearTimeout(timer); };
  }, [tab]);
  useEffect(() => {
    let active = true;
    if (tab === "pipeline") { setLoading(false); return () => { active = false; }; }
    const timer = window.setTimeout(() => {
      setLoading(true);
      api.items(tab, { q: query, region: tab === "failed" ? "" : region, eventType: tab === "failed" ? "" : eventType, geoIssue: tab === "failed" ? false : geoIssue, limit: PAGE_SIZE, offset: 0 }).then((response) => {
        if (!active) return;
        setItems(response.items); setTotal(response.total); setHasMore(response.has_more);
        setSelected((current) => dirtyRef.current && current ? current : response.items.find((item) => sameItem(current, item)) ?? response.items[0] ?? null);
      }).catch((e: Error) => setError(e.message)).finally(() => { if (active) setLoading(false); });
    }, 220);
    return () => { active = false; window.clearTimeout(timer); };
  }, [eventType, geoIssue, query, region, tab]);
  useEffect(() => {
    const controller = new AbortController();
    if (!selected) { setDetail(null); setDetailLoading(false); setDetailError(null); return () => controller.abort(); }
    setDetail(null); setDetailLoading(true); setDetailError(null);
    api.detail(selected.kind, selected.id, controller.signal)
      .then(setDetail)
      .catch((e: Error) => { if (!controller.signal.aborted) setDetailError(e.message); })
      .finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => controller.abort();
  }, [detailRetry, selected]);
  useEffect(() => {
    if (!dirty) return;
    const preventUnload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", preventUnload);
    return () => window.removeEventListener("beforeunload", preventUnload);
  }, [dirty]);

  const confirmDiscard = () => !dirty || window.confirm("Vous avez des modifications non enregistrées. Quitter cette fiche sans enregistrer ?");
  const selectItem = (item: ListItem) => {
    if (!sameItem(selected, item)) {
      if (!confirmDiscard()) return;
      setDirty(false);
      setSelected(item);
    }
    if (detailOpen) return;
    setDetailOpen(true);
    window.requestAnimationFrame(() => {
      const backButton = backToQueueRef.current;
      if (!backButton?.getClientRects().length) return;
      window.scrollTo(0, 0);
      backButton.focus({ preventScroll: true });
    });
  };
  const returnToQueue = () => {
    setDetailOpen(false);
    window.requestAnimationFrame(() => {
      const workspace = workspaceRef.current;
      const target = workspace?.querySelector<HTMLElement>(".queue-card.selected")
        ?? workspace?.querySelector<HTMLElement>(".search input");
      target?.focus();
    });
  };
  const selectTab = (next: Tab) => {
    if (next !== tab && confirmDiscard()) {
      setDirty(false);
      setDetailOpen(false);
      setTab(next);
    }
  };
  useEffect(() => {
    const navigate = (event: KeyboardEvent) => {
      if (tab === "pipeline" || !event.altKey || (event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
      event.preventDefault();
      const currentIndex = selected ? items.findIndex((item) => sameItem(selected, item)) : -1;
      const nextIndex = event.key === "ArrowDown" ? Math.min(currentIndex + 1, items.length - 1) : Math.max(currentIndex - 1, 0);
      if (items[nextIndex]) selectItem(items[nextIndex]);
    };
    window.addEventListener("keydown", navigate);
    return () => window.removeEventListener("keydown", navigate);
  }, [dirty, items, selected, tab]);

  const updateCounts = (counts: Meta["counts"]) => setMeta((current) => current ? { ...current, counts } : current);
  const removeAndAdvance = (removed: Detail) => {
    setItems((current) => {
      const remaining = current.filter((item) => !sameItem(item, removed));
      setSelected(remaining[0] ?? null);
      return remaining;
    });
    setTotal((current) => Math.max(0, current - 1));
  };
  const handleSaved = (savedDetail: Detail, fields: EventFields) => {
    setNeedsPublish(true);
    if ((tab === "pending" && savedDetail.kind === "review_case") || savedDetail.kind === "failed_job") { removeAndAdvance(savedDetail); return; }
    setItems((current) => current.map((item) => sameItem(item, savedDetail) ? {
      ...item, summary: fields.factual_summary, event_type: fields.event_type || null, region: fields.region || null,
      city: fields.city || null, death_count: fields.death_count, location_precision: fields.location_precision || null,
      has_coords: fields.latitude !== null && fields.longitude !== null,
    } : item));
    setDetail((current) => current && current.id === savedDetail.id && current.kind === savedDetail.kind ? { ...current, fields: structuredClone(fields) } : current);
  };
  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const response = await api.items(tab, { q: query, region: tab === "failed" ? "" : region, eventType: tab === "failed" ? "" : eventType, geoIssue: tab === "failed" ? false : geoIssue, limit: PAGE_SIZE, offset: items.length });
      setItems((current) => [...current, ...response.items.filter((next) => !current.some((item) => sameItem(item, next)))]);
      setTotal(response.total); setHasMore(response.has_more);
    } catch (e) { setError((e as Error).message); } finally { setLoadingMore(false); }
  };
  const publish = async () => {
    setBusy(true);
    try {
      const result = await api.publish();
      setNeedsPublish(false);
      notify(result.public_url
        ? `${result.active_events_count} événements publiés en local + en ligne (${result.public_url.replace(/^https?:\/\//, "")})`
        : `${result.active_events_count} événements actifs · ${result.geolocated_events_count} géolocalisés · delta=${result.reconciliation_delta}`);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const resetFilters = () => { setQuery(""); setRegion(""); setEventType(""); setGeoIssue(false); };

  return <div className="app-shell">
    <header className="topbar">
      <div className="brand"><div className="brand-mark"><ShieldCheck size={18}/></div><div><h1>Cameroon DataViz · Admin Fact-Checking</h1><span className="privacy"><LockKeyhole size={10}/> {window.location.host || "Admin privé"}</span></div></div>
      <nav className="tabs" aria-label="Navigation administration">{(["pending", "published", "rejected", "failed", "pipeline"] as Tab[]).map((value) => {
        const pipelineActive = value === "pipeline" && pipelineStatus && ["RUNNING", "PAUSED", "STOPPING"].includes(pipelineStatus.state);
        const label = value === "pending" ? "À vérifier" : value === "published" ? "Publiés" : value === "rejected" ? "Rejetés" : value === "failed" ? "Échecs IA" : "Pipeline IA";
        const queueCount = value === "pipeline" ? null : meta?.counts[value];
        const failedBadge = value === "failed" && (queueCount ?? 0) > 0;
        return <button key={value} className={`${tab === value ? "active" : ""} ${value === "pipeline" ? "pipeline-tab" : ""}`} aria-current={tab === value ? "page" : undefined} onClick={() => selectTab(value)}>{pipelineActive && <i/>}{label} {value === "pipeline" ? pipelineActive && <b>{pipelineStatus.batch.percent}%</b> : <b className={failedBadge ? "failed-badge" : undefined}>{queueCount ?? "—"}</b>}</button>;
      })}</nav>
      <div className="top-actions"><button className="icon-button" aria-label={`Activer le mode ${theme === "dark" ? "clair" : "sombre"}`} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? <Sun size={17}/> : <Moon size={17}/>}</button><span className="operator"><span/> {meta?.operator_id ?? "…"}</span><a className="public-map-link" href={meta?.public_web_url || "http://127.0.0.1:8080"} target="_blank" rel="noreferrer">Carte publique ↗</a><button className={`button primary publish ${needsPublish ? "needs-publish" : ""}`} title={meta?.public_web_url ? "Exporter en local et déployer en ligne sur Cloudflare" : "Exporter le snapshot local"} disabled={busy} onClick={() => void publish()}><RefreshCw size={15} className={busy ? "spin" : ""}/> Publier sur le site{needsPublish ? " •" : ""}</button></div>
    </header>
    {tab === "pipeline" ? pipelineStatus ? <PipelinePanel status={pipelineStatus} onStatus={setPipelineStatus} onError={setError}/> : <main className="pipeline-loading">Chargement du pipeline…</main> : <main ref={workspaceRef} className={`workspace ${detailOpen && selected ? "detail-is-open" : ""}`}>
      <div className="detail-navigation">
        <button ref={backToQueueRef} type="button" className="button neutral" onClick={returnToQueue}><ArrowLeft size={16}/> Retour à la liste</button>
        {detail && meta && <a className="button neutral" href="#review-form">Aller au formulaire</a>}
      </div>
      <Queue isFailed={tab === "failed"} items={items} selected={selected} query={query} region={region} eventType={eventType} geoIssue={geoIssue} meta={meta} total={total} hasMore={hasMore} loading={loading} loadingMore={loadingMore} hasActiveFilters={tab === "failed" ? Boolean(query) : Boolean(query || region || eventType || geoIssue)} onQuery={setQuery} onRegion={setRegion} onEventType={setEventType} onGeoIssue={setGeoIssue} onReset={resetFilters} onLoadMore={loadMore} onSelect={selectItem}/>
      <Source detail={detail} meta={meta} loading={detailLoading} error={detailError} onRetry={() => setDetailRetry((value) => value + 1)}/>
      <ReviewForm detail={detail} meta={meta} loading={detailLoading} error={detailError} onRetry={() => setDetailRetry((value) => value + 1)} busy={busy} onDirtyChange={setDirty} onBusy={setBusy} onError={setError} onNotify={notify} onCounts={updateCounts} onSaved={handleSaved} onRemove={(removed) => { setNeedsPublish(true); removeAndAdvance(removed); }}/>
    </main>}
    {toast && <div role="status" aria-live="polite" className="toast success"><Check size={17}/>{toast}</div>}{error && <div role="status" aria-live="polite" className="toast error"><X size={17}/><span>{error}</span><button aria-label="Fermer la notification" onClick={() => setError(null)}><X size={14}/></button></div>}
  </div>;
}

interface QueueProps {
  isFailed: boolean; items: ListItem[]; selected: ListItem | null; query: string; region: string; eventType: string; geoIssue: boolean; meta: Meta | null; total: number; hasMore: boolean; loading: boolean; loadingMore: boolean; hasActiveFilters: boolean;
  onQuery: (value: string) => void; onRegion: (value: string) => void; onEventType: (value: string) => void; onGeoIssue: (value: boolean) => void; onReset: () => void; onLoadMore: () => Promise<void>; onSelect: (value: ListItem) => void;
}

function Queue(props: QueueProps) {
  const { isFailed, items, selected, query, region, eventType, geoIssue, meta, total, hasMore, loading, loadingMore, hasActiveFilters } = props;
  return <aside className="queue"><div className="search"><Search size={15}/><input aria-label="Rechercher dans la file" value={query} onChange={(e) => props.onQuery(e.target.value)} placeholder={isFailed ? "Rechercher ID, erreur, extrait…" : "Rechercher ID, type, ville…"}/></div>
    {!isFailed && <div className="queue-filters"><select aria-label="Filtrer par région" value={region} onChange={(e) => props.onRegion(e.target.value)}><option value="">Toutes régions</option>{meta?.geo_ref.regions.map((value) => <option key={value}>{value}</option>)}</select><select aria-label="Filtrer par catégorie" value={eventType} onChange={(e) => props.onEventType(e.target.value)}><option value="">Toutes catégories</option>{Object.keys(meta?.taxonomy.event_types ?? {}).map((value) => <option key={value} value={value}>{taxonomyLabel(value)}</option>)}</select><button type="button" className={`filter-chip ${geoIssue ? "selected" : ""}`} aria-pressed={geoIssue} onClick={() => props.onGeoIssue(!geoIssue)}>Sans GPS</button></div>}
    <div className="queue-results"><span>Affichés : {items.length} / {total}</span>{hasActiveFilters && <button type="button" onClick={props.onReset}>Réinitialiser</button>}</div>
    <div className="queue-list">{loading && <div className="empty">Chargement…</div>}{!loading && !items.length && <div className="empty">Aucun élément dans cette file.</div>}{items.map((item) => {
      const failedJob = item.kind === "failed_job";
      return <button key={`${item.kind}-${item.id}`} className={`queue-card ${sameItem(selected, item) ? "selected" : ""}`} onClick={() => props.onSelect(item)}><div className="queue-title"><span className={`status-dot ${failedJob ? "failed" : ""}`}/><strong>#{item.id} · {failedJob ? (item.event_type ?? "Échec IA") : taxonomyLabel(item.event_type ?? "À qualifier")}</strong><ChevronRight size={14}/></div><p>{item.summary || (failedJob ? "Aucun extrait disponible" : "Résumé non renseigné")}</p>{!failedJob && <div className="queue-badges">{item.death_count !== null && item.death_count > 0 && <span className="death-pill">{item.death_count} décès</span>}{item.has_coords === false && <span className="warning-pill">Sans GPS</span>}</div>}<div className="queue-meta"><span>{failedJob ? "Triage manuel" : (item.city ?? item.region ?? "Lieu inconnu")}</span><span>{formatDate(item.event_date ?? item.published_at)}</span></div></button>;
    })}{!loading && hasMore && <button type="button" className="load-more" disabled={loadingMore} onClick={() => void props.onLoadMore()}>{loadingMore ? "Chargement…" : "Charger 50 suivants"}</button>}</div>
  </aside>;
}

function highlightedText(text: string, quotes: string[]) {
  if (!quotes.length) return text;
  const valid = quotes.filter(Boolean).sort((a, b) => b.length - a.length);
  if (!valid.length) return text;
  const regex = new RegExp(`(${valid.map((q) => q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return text.split(regex).map((part, index) => valid.some((q) => q.toLocaleLowerCase("fr") === part.toLocaleLowerCase("fr")) ? <mark key={index}>{part}</mark> : part);
}

function DetailState({ loading, error, onRetry, empty }: { loading: boolean; error: string | null; onRetry: () => void; empty: string }) {
  return <div className="card skeleton">{loading ? "Chargement de la fiche…" : error ? <><span>{error}</span><button type="button" onClick={onRetry}>Réessayer</button></> : empty}</div>;
}

function Source({ detail, meta, loading, error, onRetry }: { detail: Detail | null; meta: Meta | null; loading: boolean; error: string | null; onRetry: () => void }) {
  if (!detail) return <section className="source"><DetailState loading={loading} error={error} onRetry={onRetry} empty="Sélectionnez un élément pour afficher la source."/></section>;
  const handle = meta ? telegramHandle(meta) : "";
  const telegramUrl = handle && detail.telegram_message_id ? `https://t.me/${handle}/${detail.telegram_message_id}` : null;
  const failedJob = detail.kind === "failed_job";
  return <section className="source"><article className="card"><div className="card-head"><div><span className="eyebrow">SOURCE ORIGINALE</span><h2>Message Telegram #{detail.telegram_message_id ?? "—"}</h2><p>{formatDate(detail.published_at)}</p></div>{telegramUrl && <a className="source-link" href={telegramUrl} target="_blank" rel="noreferrer">Voir sur Telegram <ExternalLink size={13}/></a>}</div><div className="message-text">{highlightedText(detail.clean_text, failedJob ? [] : detail.evidence_quotes)}</div></article><article className="card evidence"><div className="card-head"><div><span className="eyebrow">ÉLÉMENTS PROBANTS</span><h2>{failedJob ? "Échec IA · Triage manuel" : "Citations extraites par Qwen 2.5"}</h2></div>{detail.confidence !== null && <span className="confidence">Confiance {Math.round(detail.confidence * 100)}%</span>}</div><div className="model-row">{detail.model_name && <span>{detail.model_name}</span>}{detail.prompt_version && <span>{detail.prompt_version}</span>}</div>{detail.evidence_quotes.length ? detail.evidence_quotes.map((quote, index) => <blockquote key={index}>« {quote} »</blockquote>) : <p className="muted">{failedJob ? "Aucun détail d’erreur enregistré." : "Aucune citation extraite."}</p>}</article></section>;
}

interface ReviewFormProps { detail: Detail | null; meta: Meta | null; loading: boolean; error: string | null; onRetry: () => void; busy: boolean; onDirtyChange: (value: boolean) => void; onBusy: (value: boolean) => void; onError: (value: string) => void; onNotify: (value: string) => void; onCounts: (value: Meta["counts"]) => void; onSaved: (detail: Detail, fields: EventFields) => void; onRemove: (detail: Detail) => void; }

function ReviewForm({ detail, meta, loading, error, onRetry, busy, onDirtyChange, onBusy, onError, onNotify, onCounts, onSaved, onRemove }: ReviewFormProps) {
  const [fields, setFields] = useState<EventFields | null>(null);
  const [decision, setDecision] = useState<Decision>("CREATE_EVENT");
  const [targetId, setTargetId] = useState<number | null>(null);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  useEffect(() => { if (detail) { setFields(structuredClone(detail.fields)); setDecision(detail.kind === "event" ? "UPDATE_EVENT" : "CREATE_EVENT"); setTargetId(null); setRejectOpen(false); setRejectReason(""); } }, [detail]);
  const save = useCallback(async () => {
    if (!detail || !fields || busy || (decision === "LINK_EXISTING" && targetId === null)) return;
    onBusy(true);
    try { const result = await api.save(detail, { decision, target_event_id: decision === "LINK_EXISTING" ? targetId : null, fields }); onCounts(result.counts); onNotify(`Événement #${result.event_id} enregistré avec succès.`); onSaved(detail, fields); }
    catch (e) { onError((e as Error).message); } finally { onBusy(false); }
  }, [busy, decision, detail, fields, onBusy, onCounts, onError, onNotify, onSaved, targetId]);
  useEffect(() => { const shortcut = (event: KeyboardEvent) => { if ((event.ctrlKey || event.metaKey) && event.key.toLocaleLowerCase("fr") === "s") { event.preventDefault(); void save(); } }; window.addEventListener("keydown", shortcut); return () => window.removeEventListener("keydown", shortcut); }, [save]);
  const subtypes = useMemo(() => fields && meta ? meta.taxonomy.event_types[fields.event_type] ?? [] : [], [fields, meta]);
  const dirty = Boolean(detail && fields && isFieldsDirty(fields, detail.fields));
  useEffect(() => { onDirtyChange(dirty); return () => onDirtyChange(false); }, [dirty, onDirtyChange]);
  if (!detail || !fields || !meta) return <section className="review"><DetailState loading={loading} error={error} onRetry={onRetry} empty="Le formulaire apparaîtra ici."/></section>;

  const set = <K extends keyof EventFields>(key: K, value: EventFields[K]) => setFields((current) => current ? { ...current, [key]: value } : current);
  const selectCity = (name: string) => { const city = meta.geo_ref.cities[name]; setFields((current) => current ? city ? { ...current, city: name, region: city.region, department: city.department ?? current.department, latitude: city.latitude, longitude: city.longitude, location_precision: ["NEIGHBORHOOD", "EXACT"].includes(current.location_precision) ? current.location_precision : "CITY" } : { ...current, city: name } : current); };
  const selectNeighborhood = (name: string) => { const area = meta.geo_ref.neighborhoods[name]; const city = area ? meta.geo_ref.cities[area.city] : undefined; setFields((current) => current ? area ? { ...current, neighborhood: name, city: area.city, region: city?.region ?? current.region, department: city?.department ?? current.department, latitude: area.latitude, longitude: area.longitude, location_precision: "NEIGHBORHOOD" } : { ...current, neighborhood: name } : current); };
  const toggleTag = (tag: string) => set("context_tags", fields.context_tags.includes(tag) ? fields.context_tags.filter((value) => value !== tag) : [...fields.context_tags, tag]);
  const reject = async () => { onBusy(true); try { const result = await api.reject(detail, rejectReason || undefined); onCounts(result.counts); onNotify(detail.kind === "failed_job" ? "Échec ignoré (hors sujet)." : "Élément rejeté comme faux positif."); onRemove(detail); } catch (e) { onError((e as Error).message); } finally { onBusy(false); } };
  const restore = async () => { onBusy(true); try { const result = await api.restore(detail.id); onCounts(result.counts); onNotify(`Événement #${result.event_id} restauré et prêt à republier.`); onRemove(detail); } catch (e) { onError((e as Error).message); } finally { onBusy(false); } };

  const failedJob = detail.kind === "failed_job";
  return <section className="review"><form id="review-form" className="card form-card" onSubmit={(event) => { event.preventDefault(); void save(); }}><div className="form-title"><div><span className="eyebrow">REVUE HUMAINE</span><h2>Correction & validation</h2></div><div className="form-state">{dirty && <><span className="modified-pill">Modifié</span><button type="button" className="reset-edits" onClick={() => setFields(structuredClone(detail.fields))}>Annuler</button></>}<span className="id-pill">{detail.kind === "event" ? "Événement" : failedJob ? "Échec" : "Cas"} #{detail.id}</span></div></div>
    <FormSection title="Catégorisation"><div className="grid three"><Field label="Catégorie"><select value={fields.event_type} onChange={(event) => { set("event_type", event.target.value); set("event_subtype", ""); }}><option value="">Sélectionner…</option>{Object.keys(meta.taxonomy.event_types).map((value) => <option key={value} value={value}>{taxonomyLabel(value)}</option>)}</select></Field><Field label="Sous-catégorie"><select value={fields.event_subtype} onChange={(event) => set("event_subtype", event.target.value)}><option value="">Non précisée</option>{subtypes.map((value) => <option key={value} value={value}>{taxonomyLabel(value)}</option>)}</select></Field><Field label="Arme / Moyen"><input value={fields.weapon_raw} onChange={(event) => set("weapon_raw", event.target.value)} placeholder="Ex. arme à feu"/></Field></div></FormSection>
    <FormSection title="Tags de contexte"><div className="chips">{meta.taxonomy.context_tags.map((tag) => <button type="button" className={fields.context_tags.includes(tag) ? "selected" : ""} key={tag} onClick={() => toggleTag(tag)}>{fields.context_tags.includes(tag) && <Check size={11}/>} {contextLabel(tag)}</button>)}</div></FormSection>
    <FormSection title="Localisation Cameroun" extra={fields.latitude !== null && fields.longitude !== null ? <span className="gps"><MapPin size={11}/> GPS vérifié · {fields.latitude.toFixed(4)}, {fields.longitude.toFixed(4)}</span> : <span className="gps-warning">Sans GPS</span>}><div className="grid three"><Field label="Région"><select value={fields.region} onChange={(event) => set("region", event.target.value)}><option value="">Sélectionner…</option>{meta.geo_ref.regions.map((value) => <option key={value}>{value}</option>)}</select></Field><Field label="Département"><input value={fields.department} onChange={(event) => set("department", event.target.value)}/></Field><Field label="Ville"><input list="cities" value={fields.city} onChange={(event) => selectCity(event.target.value)}/><datalist id="cities">{Object.keys(meta.geo_ref.cities).map((value) => <option key={value} value={value}/>)}</datalist></Field><Field label="Quartier"><input list="neighborhoods" value={fields.neighborhood} onChange={(event) => selectNeighborhood(event.target.value)}/><datalist id="neighborhoods">{Object.entries(meta.geo_ref.neighborhoods).filter(([, value]) => !fields.city || value.city === fields.city).map(([value]) => <option key={value} value={value}/>)}</datalist></Field><Field label="Localité / Axe"><input value={fields.locality} onChange={(event) => set("locality", event.target.value)}/></Field><Field label="Précision"><select value={fields.location_precision} onChange={(event) => set("location_precision", event.target.value)}>{locationPrecisions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field></div></FormSection>
    <FormSection title="Datation"><div className="grid three"><Field label={<span className="date-label">Date rapportée <button type="button" disabled={!detail.published_at} onClick={() => setFields((current) => current ? { ...current, event_date: detail.published_at!.slice(0, 10), temporal_precision: current.temporal_precision === "UNKNOWN" ? "DAY" : current.temporal_precision } : current)}>= Date pub.</button></span>}><input type="date" value={fields.event_date} onChange={(event) => set("event_date", event.target.value)}/></Field><Field label="Heure"><input type="time" value={fields.event_time} onChange={(event) => set("event_time", event.target.value)}/></Field><Field label="Précision temporelle"><select value={fields.temporal_precision} onChange={(event) => set("temporal_precision", event.target.value)}>{temporalPrecisions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field></div></FormSection>
    <FormSection title="Bilans humains" extra={<span className="section-note">Vide = Non précisé</span>}><div className="grid impacts">{impacts.map(([key, label]) => <Field label={label} key={key}><input type="number" min="0" value={fields[key] ?? ""} placeholder="—" onChange={(event) => set(key, parseNullableImpact(event.target.value))}/></Field>)}</div></FormSection>
    <FormSection title="Rapprochement & Résumé"><div className="grid two"><Field label="Décision de rapprochement"><select value={decision} onChange={(event) => setDecision(event.target.value as Decision)}>{failedJob ? <option value="CREATE_EVENT">Créer un nouvel événement (triage manuel)</option> : detail.kind === "review_case" ? <><option value="CREATE_EVENT">Créer un nouvel événement</option><option value="LINK_EXISTING">Rattacher à un événement existant</option></> : <option value="UPDATE_EVENT">Mettre à jour l’événement</option>}</select></Field>{decision === "LINK_EXISTING" && <Field label="Événement cible"><select required value={targetId ?? ""} onChange={(event) => setTargetId(Number(event.target.value))}><option value="">Sélectionner…</option>{detail.matching_candidates.map((value) => <option key={value.event_id} value={value.event_id}>#{value.event_id} · {value.label}</option>)}</select></Field>}</div><Field label="Résumé factuel public (sans PII)"><textarea rows={3} value={fields.factual_summary} onChange={(event) => set("factual_summary", event.target.value)} placeholder="Décrire uniquement les faits vérifiés…"/></Field></FormSection>
    {rejectOpen && <div className="reject-panel"><Field label="Motif du rejet (optionnel)"><input autoFocus value={rejectReason} onChange={(event) => setRejectReason(event.target.value)} placeholder="Ex. doublon ou faux positif"/></Field><button type="button" className="button danger solid" disabled={busy} onClick={() => void reject()}>Confirmer le rejet</button><button type="button" className="button neutral" onClick={() => { setRejectOpen(false); setRejectReason(""); }}>Annuler</button></div>}
    <footer className="action-bar">{detail.kind === "event" && detail.status !== "ACTIVE" ? <button type="button" className="button restore" disabled={busy} onClick={() => void restore()}>Restaurer (republier)</button> : <button type="button" className="button danger" disabled={busy} onClick={() => setRejectOpen(true)}>{failedJob ? "Hors sujet / Ignorer" : "Rejeter / Faux positif"}</button>}<span className="shortcut-hint">Ctrl+S · Alt+↑/↓</span><button className="button primary" disabled={busy || (decision === "LINK_EXISTING" && targetId === null)}>{busy ? "Enregistrement…" : failedJob ? "Créer & Publier" : "Valider & Enregistrer"}</button></footer>
  </form></section>;
}

function FormSection({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) { return <fieldset><legend><span>{title}</span>{extra}</legend>{children}</fieldset>; }
function Field({ label, children }: { label: ReactNode; children: ReactNode }) { return <label className="field"><span>{label}</span>{children}</label>; }
