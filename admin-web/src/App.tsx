import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Check, ChevronRight, ExternalLink, LockKeyhole, MapPin, Moon, RefreshCw, Search, ShieldCheck, Sun, X } from "lucide-react";
import { api } from "./lib/api";
import { contextLabel, formatDate, parseNullableImpact, taxonomyLabel } from "./lib/helpers";
import type { Detail, EventFields, ListItem, Meta, Tab } from "./lib/types";

type Theme = "dark" | "light";
type Decision = "CREATE_EVENT" | "LINK_EXISTING" | "UPDATE_EVENT";
type ImpactKey = "death_count" | "injured_count" | "kidnapped_count" | "missing_count" | "displaced_count" | "arrested_count" | "rescued_count";
const impacts: Array<[ImpactKey, string]> = [["death_count", "Décès"], ["injured_count", "Blessés"], ["kidnapped_count", "Kidnappés"], ["missing_count", "Disparus"], ["displaced_count", "Déplacés"], ["arrested_count", "Interpellés"], ["rescued_count", "Secourus"]];
const locationPrecisions = [["EXACT", "Exacte"], ["NEIGHBORHOOD", "Quartier"], ["CITY", "Ville"], ["REGION", "Région"], ["UNKNOWN", "Non précisée"]];
const temporalPrecisions = [["EXACT", "Exacte"], ["DAY", "Jour"], ["APPROXIMATE", "Approximative"], ["UNKNOWN", "Non précisée"]];

function initialTheme(): Theme { return localStorage.getItem("cameroon-admin-theme") === "light" ? "light" : "dark"; }
function telegramHandle(meta: Meta): string { return (meta.public_channel_username ?? localStorage.getItem("cameroon-dataviz-telegram-channel") ?? "").replace(/^@/, ""); }

export default function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [tab, setTab] = useState<Tab>("pending");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<ListItem[]>([]);
  const [selected, setSelected] = useState<ListItem | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const notify = useCallback((message: string) => { setToast(message); window.setTimeout(() => setToast(null), 4200); }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem("cameroon-admin-theme", theme); }, [theme]);
  useEffect(() => { api.meta().then(setMeta).catch((e: Error) => setError(e.message)); }, []);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setLoading(true);
      api.items(tab, query).then(({ items: next }) => {
        setItems(next); setSelected((current) => next.find((item) => item.id === current?.id && item.kind === current.kind) ?? next[0] ?? null);
      }).catch((e: Error) => setError(e.message)).finally(() => setLoading(false));
    }, 220);
    return () => window.clearTimeout(timer);
  }, [tab, query]);
  useEffect(() => {
    if (!selected) { setDetail(null); return; }
    setDetail(null);
    api.detail(selected.kind, selected.id).then(setDetail).catch((e: Error) => setError(e.message));
  }, [selected]);

  const updateCounts = (counts: Meta["counts"]) => setMeta((current) => current ? { ...current, counts } : current);
  const advance = () => {
    const index = selected ? items.findIndex((item) => item.id === selected.id && item.kind === selected.kind) : -1;
    setSelected(items[index + 1] ?? items[0] ?? null);
  };
  const removeAndAdvance = (removed: Detail) => {
    const remaining = items.filter((item) => !(item.id === removed.id && item.kind === removed.kind));
    setItems(remaining); setSelected(remaining[0] ?? null);
  };
  const publish = async () => {
    setBusy(true);
    try { const result = await api.publish(); notify(`${result.active_events_count} événements actifs · ${result.geolocated_events_count} géolocalisés · delta=${result.reconciliation_delta}`); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };

  return <div className="app-shell">
    <header className="topbar">
      <div className="brand"><div className="brand-mark"><ShieldCheck size={18}/></div><div><h1>Cameroon DataViz · Admin Fact-Checking</h1><span className="privacy"><LockKeyhole size={10}/> Privé · 127.0.0.1:8081</span></div></div>
      <nav className="tabs" aria-label="Files de validation">{(["pending", "published", "rejected"] as Tab[]).map((value) => <button key={value} className={tab === value ? "active" : ""} onClick={() => setTab(value)}>{value === "pending" ? "À vérifier" : value === "published" ? "Publiés" : "Rejetés"} <b>{meta?.counts[value] ?? "—"}</b></button>)}</nav>
      <div className="top-actions">
        <button className="icon-button" aria-label={`Activer le mode ${theme === "dark" ? "clair" : "sombre"}`} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? <Sun size={17}/> : <Moon size={17}/>}</button>
        <span className="operator"><span/> {meta?.operator_id ?? "…"}</span>
        <button className="button primary publish" disabled={busy} onClick={publish}><RefreshCw size={15} className={busy ? "spin" : ""}/> Republier sur la carte</button>
      </div>
    </header>
    <main className="workspace">
      <Queue items={items} selected={selected} query={query} loading={loading} onQuery={setQuery} onSelect={setSelected}/>
      <Source detail={detail} meta={meta}/>
      <ReviewForm detail={detail} meta={meta} busy={busy} onBusy={setBusy} onError={setError} onNotify={notify} onCounts={updateCounts} onAdvance={advance} onRemove={removeAndAdvance}/>
    </main>
    {toast && <div className="toast success"><Check size={17}/>{toast}</div>}
    {error && <div className="toast error"><X size={17}/><span>{error}</span><button onClick={() => setError(null)}><X size={14}/></button></div>}
  </div>;
}

function Queue({ items, selected, query, loading, onQuery, onSelect }: { items: ListItem[]; selected: ListItem | null; query: string; loading: boolean; onQuery: (v: string) => void; onSelect: (v: ListItem) => void }) {
  return <aside className="queue"><div className="search"><Search size={15}/><input aria-label="Rechercher dans la file" value={query} onChange={(e) => onQuery(e.target.value)} placeholder="Rechercher ID, type, ville…"/></div>
      <div className="queue-list">{loading && <div className="empty">Chargement…</div>}{!loading && !items.length && <div className="empty">Aucun élément dans cette file.</div>}{items.map((item) => <button key={`${item.kind}-${item.id}`} className={`queue-card ${selected?.id === item.id && selected?.kind === item.kind ? "selected" : ""}`} onClick={() => onSelect(item)}>
      <div className="queue-title"><span className="status-dot"/><strong>#{item.id} · {taxonomyLabel(item.event_type ?? "À qualifier")}</strong><ChevronRight size={14}/></div>
      <p>{item.summary || "Résumé non renseigné"}</p><div className="queue-meta"><span>{item.city ?? item.region ?? "Lieu inconnu"}</span><span>{formatDate(item.event_date ?? item.published_at)}</span></div>
    </button>)}</div></aside>;
}

function highlightedText(text: string, quotes: string[]) {
  if (!quotes.length) return text;
  const valid = quotes.filter(Boolean).sort((a, b) => b.length - a.length);
  if (!valid.length) return text;
  const escaped = valid.map((q) => q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const regex = new RegExp(`(${escaped.join("|")})`, "gi");
  return text.split(regex).map((part, index) => valid.some((q) => q.toLocaleLowerCase("fr") === part.toLocaleLowerCase("fr")) ? <mark key={index}>{part}</mark> : part);
}

function Source({ detail, meta }: { detail: Detail | null; meta: Meta | null }) {
  if (!detail) return <section className="source"><div className="card skeleton">Sélectionnez un élément pour afficher la source.</div></section>;
  const handle = meta ? telegramHandle(meta) : "";
  const telegramUrl = handle && detail.telegram_message_id ? `https://t.me/${handle}/${detail.telegram_message_id}` : null;
  return <section className="source">
    <article className="card"><div className="card-head"><div><span className="eyebrow">SOURCE ORIGINALE</span><h2>Message Telegram #{detail.telegram_message_id ?? "—"}</h2><p>{formatDate(detail.published_at)}</p></div>{telegramUrl && <a className="source-link" href={telegramUrl} target="_blank" rel="noreferrer">Voir sur Telegram <ExternalLink size={13}/></a>}</div><div className="message-text">{highlightedText(detail.clean_text, detail.evidence_quotes)}</div></article>
    <article className="card evidence"><div className="card-head"><div><span className="eyebrow">ÉLÉMENTS PROBANTS</span><h2>Citations extraites par Qwen 2.5</h2></div>{detail.confidence !== null && <span className="confidence">Confiance {Math.round(detail.confidence * 100)}%</span>}</div>
      <div className="model-row">{detail.model_name && <span>{detail.model_name}</span>}{detail.prompt_version && <span>{detail.prompt_version}</span>}</div>
      {detail.evidence_quotes.length ? detail.evidence_quotes.map((quote, i) => <blockquote key={i}>« {quote} »</blockquote>) : <p className="muted">Aucune citation extraite.</p>}
    </article>
  </section>;
}

function ReviewForm({ detail, meta, busy, onBusy, onError, onNotify, onCounts, onAdvance, onRemove }: { detail: Detail | null; meta: Meta | null; busy: boolean; onBusy: (v: boolean) => void; onError: (v: string) => void; onNotify: (v: string) => void; onCounts: (v: Meta["counts"]) => void; onAdvance: () => void; onRemove: (v: Detail) => void }) {
  const [fields, setFields] = useState<EventFields | null>(null);
  const [decision, setDecision] = useState<Decision>("CREATE_EVENT");
  const [targetId, setTargetId] = useState<number | null>(null);
  useEffect(() => { if (detail) { setFields(structuredClone(detail.fields)); setDecision(detail.kind === "event" ? "UPDATE_EVENT" : "CREATE_EVENT"); setTargetId(null); } }, [detail]);
  const set = <K extends keyof EventFields>(key: K, value: EventFields[K]) => setFields((current) => current ? { ...current, [key]: value } : current);
  const subtypes = useMemo(() => fields && meta ? meta.taxonomy.event_types[fields.event_type] ?? [] : [], [fields, meta]);
  if (!detail || !fields || !meta) return <section className="review"><div className="card skeleton">Le formulaire apparaîtra ici.</div></section>;
  const selectCity = (name: string) => { set("city", name); const city = meta.geo_ref.cities[name]; if (city) setFields((f) => f ? { ...f, city: name, region: city.region, department: city.department ?? f.department, latitude: city.latitude, longitude: city.longitude } : f); };
  const selectNeighborhood = (name: string) => { set("neighborhood", name); const area = meta.geo_ref.neighborhoods[name]; const city = area ? meta.geo_ref.cities[area.city] : undefined; if (area) setFields((f) => f ? { ...f, neighborhood: name, city: area.city, region: city?.region ?? f.region, department: city?.department ?? f.department, latitude: area.latitude, longitude: area.longitude } : f); };
  const toggleTag = (tag: string) => set("context_tags", fields.context_tags.includes(tag) ? fields.context_tags.filter((value) => value !== tag) : [...fields.context_tags, tag]);
  const save = async () => { onBusy(true); try { const result = await api.save(detail, { decision, target_event_id: decision === "LINK_EXISTING" ? targetId : null, fields }); onCounts(result.counts); onNotify(`Événement #${result.event_id} enregistré avec succès.`); onRemove(detail); } catch (e) { onError((e as Error).message); } finally { onBusy(false); } };
  const reject = async () => { const reason = window.prompt("Motif du rejet (optionnel)") ?? undefined; if (reason === undefined) return; onBusy(true); try { const result = await api.reject(detail, reason); onCounts(result.counts); onNotify("Élément rejeté comme faux positif."); onRemove(detail); } catch (e) { onError((e as Error).message); } finally { onBusy(false); } };
  return <section className="review"><form className="card form-card" onSubmit={(e) => { e.preventDefault(); void save(); }}><div className="form-title"><div><span className="eyebrow">REVUE HUMAINE</span><h2>Correction & validation</h2></div><span className="id-pill">{detail.kind === "event" ? "Événement" : "Cas"} #{detail.id}</span></div>
    <FormSection title="Catégorisation"><div className="grid three"><Field label="Catégorie"><select value={fields.event_type} onChange={(e) => { set("event_type", e.target.value); set("event_subtype", ""); }}><option value="">Sélectionner…</option>{Object.keys(meta.taxonomy.event_types).map((v) => <option key={v} value={v}>{taxonomyLabel(v)}</option>)}</select></Field><Field label="Sous-catégorie"><select value={fields.event_subtype} onChange={(e) => set("event_subtype", e.target.value)}><option value="">Non précisée</option>{subtypes.map((v) => <option key={v} value={v}>{taxonomyLabel(v)}</option>)}</select></Field><Field label="Arme / Moyen"><input value={fields.weapon_raw} onChange={(e) => set("weapon_raw", e.target.value)} placeholder="Ex. arme à feu"/></Field></div></FormSection>
    <FormSection title="Tags de contexte"><div className="chips">{meta.taxonomy.context_tags.map((tag) => <button type="button" className={fields.context_tags.includes(tag) ? "selected" : ""} key={tag} onClick={() => toggleTag(tag)}>{fields.context_tags.includes(tag) && <Check size={11}/>} {contextLabel(tag)}</button>)}</div></FormSection>
    <FormSection title="Localisation Cameroun" extra={fields.latitude !== null && fields.longitude !== null ? <span className="gps"><MapPin size={11}/> GPS vérifié · {fields.latitude.toFixed(4)}, {fields.longitude.toFixed(4)}</span> : null}><div className="grid three"><Field label="Région"><select value={fields.region} onChange={(e) => set("region", e.target.value)}><option value="">Sélectionner…</option>{meta.geo_ref.regions.map((v) => <option key={v}>{v}</option>)}</select></Field><Field label="Département"><input value={fields.department} onChange={(e) => set("department", e.target.value)}/></Field><Field label="Ville"><input list="cities" value={fields.city} onChange={(e) => selectCity(e.target.value)}/><datalist id="cities">{Object.keys(meta.geo_ref.cities).map((v) => <option key={v} value={v}/>)}</datalist></Field><Field label="Quartier"><input list="neighborhoods" value={fields.neighborhood} onChange={(e) => selectNeighborhood(e.target.value)}/><datalist id="neighborhoods">{Object.entries(meta.geo_ref.neighborhoods).filter(([, v]) => !fields.city || v.city === fields.city).map(([v]) => <option key={v} value={v}/>)}</datalist></Field><Field label="Localité / Axe"><input value={fields.locality} onChange={(e) => set("locality", e.target.value)}/></Field><Field label="Précision"><select value={fields.location_precision} onChange={(e) => set("location_precision", e.target.value)}>{locationPrecisions.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field></div></FormSection>
    <FormSection title="Datation"><div className="grid three"><Field label="Date rapportée"><input type="date" value={fields.event_date} onChange={(e) => set("event_date", e.target.value)}/></Field><Field label="Heure"><input type="time" value={fields.event_time} onChange={(e) => set("event_time", e.target.value)}/></Field><Field label="Précision temporelle"><select value={fields.temporal_precision} onChange={(e) => set("temporal_precision", e.target.value)}>{temporalPrecisions.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field></div></FormSection>
    <FormSection title="Bilans humains" extra={<span className="section-note">Vide = Non précisé</span>}><div className="grid impacts">{impacts.map(([key, label]) => <Field label={label} key={key}><input type="number" min="0" value={fields[key] ?? ""} placeholder="—" onChange={(e) => set(key, parseNullableImpact(e.target.value))}/></Field>)}</div></FormSection>
    <FormSection title="Rapprochement & Résumé"><div className="grid two"><Field label="Décision de rapprochement"><select value={decision} onChange={(e) => setDecision(e.target.value as Decision)}>{detail.kind === "review_case" ? <><option value="CREATE_EVENT">Créer un nouvel événement</option><option value="LINK_EXISTING">Rattacher à un événement existant</option></> : <option value="UPDATE_EVENT">Mettre à jour l’événement</option>}</select></Field>{decision === "LINK_EXISTING" && <Field label="Événement cible"><select required value={targetId ?? ""} onChange={(e) => setTargetId(Number(e.target.value))}><option value="">Sélectionner…</option>{detail.matching_candidates.map((v) => <option key={v.event_id} value={v.event_id}>#{v.event_id} · {v.label}</option>)}</select></Field>}</div><Field label="Résumé factuel public (sans PII)"><textarea rows={3} value={fields.factual_summary} onChange={(e) => set("factual_summary", e.target.value)} placeholder="Décrire uniquement les faits vérifiés…"/></Field></FormSection>
    <footer className="action-bar"><button type="button" className="button danger" disabled={busy} onClick={() => void reject()}>Rejeter / Faux positif</button><button type="button" className="button neutral" onClick={onAdvance}>Passer <ChevronRight size={14}/></button><button className="button primary" disabled={busy || (decision === "LINK_EXISTING" && targetId === null)}>{busy ? "Enregistrement…" : "Valider & Enregistrer"}</button></footer>
  </form></section>;
}

function FormSection({ title, extra, children }: { title: string; extra?: ReactNode; children: ReactNode }) { return <fieldset><legend><span>{title}</span>{extra}</legend>{children}</fieldset>; }
function Field({ label, children }: { label: string; children: ReactNode }) { return <label className="field"><span>{label}</span>{children}</label>; }
