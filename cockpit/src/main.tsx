import { StrictMode, useEffect, useRef, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import type { Latency, summarizeMetrics } from "../server/metrics";
import "./styles.css";

/** Résultat d'un appel au BFF : chaque écran rend explicitement chacun de ces états. */
type Load<T> =
  | { state: "loading" }
  | { state: "ok"; data: T }
  | { state: "empty" }
  | { state: "denied" }
  | { state: "unavailable"; reason: string }
  | { state: "error"; message: string };

async function api<T>(path: string, init?: RequestInit): Promise<Load<T>> {
  try {
    const r = await fetch(path, { credentials: "same-origin", ...init });
    const body = await r.json().catch(() => ({}));
    if (r.status === 401 || r.status === 403) return { state: "denied" };
    if (r.status === 501) return { state: "unavailable", reason: String(body.unavailable ?? "non disponible") };
    if (r.status === 502) return { state: "error", message: "Passerelle injoignable" };
    if (!r.ok) return { state: "error", message: `${r.status} ${body?.error?.code ?? body?.detail ?? "erreur"}` };
    if (body == null || (Array.isArray(body) && body.length === 0)) return { state: "empty" };
    return { state: "ok", data: body as T };
  } catch {
    return { state: "error", message: "Cockpit injoignable" };
  }
}

function useApi<T>(path: string, tick = 0): Load<T> {
  const [v, setV] = useState<Load<T>>({ state: "loading" });
  useEffect(() => {
    let live = true;
    setV({ state: "loading" });
    api<T>(path).then((r) => live && setV(r));
    return () => { live = false; };
  }, [path, tick]);
  return v;
}

function View<T>({ load, children, empty = "Aucune donnée." }: { load: Load<T>; children: (d: T) => ReactNode; empty?: string }) {
  switch (load.state) {
    case "loading": return <p className="state" data-state="loading" role="status">Chargement…</p>;
    case "denied": return <p className="state denied" data-state="denied">Accès refusé : session expirée ou droits insuffisants.</p>;
    case "unavailable": return <p className="state unavailable" data-state="unavailable" role="status">Indisponible : {load.reason}.</p>;
    case "error": return <p className="state error" data-state="error" role="alert">{load.message}.</p>;
    case "empty": return <p className="state" data-state="empty">{empty}</p>;
    case "ok": return <>{children(load.data)}</>;
  }
}

const Kpi = ({ label, value }: { label: string; value: ReactNode }) => (
  <div className="kpi"><span>{label}</span><strong>{value}</strong></div>
);
const Table = ({ head, rows, label = `Tableau — ${head[0]}` }: { head: string[]; rows: ReactNode[][]; label?: string }) => (
  <div className="table-scroll" tabIndex={0} role="region" aria-label={label}>
    <table><thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody></table>
  </div>
);
const json = (v: unknown) => <pre>{JSON.stringify(v, null, 1)}</pre>;

type Overview = {
  readiness: { status: string; model: string; checks: Record<string, string> };
  metrics: ReturnType<typeof summarizeMetrics> | null;
  metrics_status: number;
};
type Models = { engine_state: string; default_model: string; models: { name: string; engine: string; tasks: string[];
  licence: string; memory_mib: number; enabled: boolean; installed?: boolean | null; breaker?: string }[] };
type Usage = { tenant: string; app: string; plan: string; limits: { counter: string; period: string; limit: number | null; used: number }[] };
type Catalog = Record<string, { name: string; status: string; priority: boolean; flag: string | null; sensitive: string | null }>;

const numberFormat = new Intl.NumberFormat("fr-FR");

function latencyRow(label: string, value: Latency | null): ReactNode[] {
  if (!value) return [label, "Aucune mesure", "—", "—", "—"];
  const display = ({ side, seconds }: Latency["p50"]) => {
    const duration = seconds < 1 ? `${numberFormat.format(seconds * 1000)} ms` : `${numberFormat.format(seconds)} s`;
    return <span className="latency-bound">{side === "atMost" ? "≤" : ">"} {duration}</span>;
  };
  return [label, numberFormat.format(value.count), display(value.p50), display(value.p95), display(value.p99)];
}

function Cockpit() {
  const [refresh, setRefresh] = useState(0);
  const o = useApi<Overview>("/api/overview", refresh);
  return <>
    <div className="dashboard-actions">
      <button type="button" className="secondary" onClick={() => setRefresh((tick) => tick + 1)}
        aria-busy={o.state === "loading"}>Actualiser</button>
    </div>
    <View load={o}>{(d) => (
    <>
      {d.readiness.status !== "ready" &&
        <p className="state unavailable" data-state="degraded" role="status">
          Passerelle en mode dégradé. Vérifiez les contrôles de disponibilité.
        </p>}
      <div className="kpis dashboard-kpis">
        <Kpi label="Passerelle" value={d.readiness.status === "ready" ? "prête" : "non prête"} />
        <Kpi label="Modèle par défaut" value={d.readiness.model} />
        <Kpi label="Requêtes HTTP (depuis le démarrage)" value={d.metrics?.http_requests ?? "—"} />
        <Kpi label="Réponses 5xx" value={d.metrics?.http_5xx ?? "—"} />
        <Kpi label="Refus de quota" value={d.metrics?.quota_rejections ?? "—"} />
        <Kpi label="Tokens de réponse (depuis le démarrage)"
          value={d.metrics ? numberFormat.format(d.metrics.tokens_by_direction.completion ?? 0) : "—"} />
      </div>
      {d.metrics === null ? (
        <p className="state unavailable" data-state="unavailable" role="status">
          Métriques indisponibles (HTTP {d.metrics_status}).
        </p>
      ) : (
        <section>
          <h2>Latences observées</h2>
          <p className="note">Bornes des histogrammes depuis le démarrage. L’inférence couvre les réponses du chat abouties.</p>
          <Table label="Latences depuis le démarrage" head={["Mesure", "Nombre", "P50", "P95", "P99"]}
            rows={[latencyRow("Requêtes HTTP", d.metrics.http_latency), latencyRow("Inférences de chat", d.metrics.inference_latency)]} />
          {d.metrics.breakers_open.length > 0 &&
            <p className="state unavailable" role="status">Disjoncteurs ouverts pour {d.metrics.breakers_open.join(", ")}.</p>}
        </section>
      )}
      <h2>Contrôles de disponibilité</h2>
      <Table head={["Contrôle", "État"]} rows={Object.entries(d.readiness.checks).map(([k, v]) => [k, <b className={v === "ok" ? "ok" : "ko"}>{v}</b>])} />
    </>)}</View>
  </>;
}

function ModelsScreen() {
  return <View load={useApi<Models>("/api/models")}>{(d) => (
    <>
      <div className="kpis"><Kpi label="Moteur" value={d.engine_state} /><Kpi label="Défaut" value={d.default_model} /></div>
      <Table head={["Modèle", "Moteur", "Tâches", "Licence", "Mémoire (Mio)", "Activé", "Installé", "Disjoncteur"]}
        rows={d.models.map((m) => [m.name, m.engine, m.tasks.join(", "), m.licence, m.memory_mib, m.enabled ? "oui" : "non",
          m.installed == null ? "inconnu" : m.installed ? "oui" : "non", m.breaker ?? "—"])} />
    </>)}</View>;
}

function Applications() {
  return <View load={useApi<Catalog>("/api/catalog")}>{(d) => (
    <Table head={["Application", "Statut", "Prioritaire", "Drapeau", "Données sensibles"]}
      rows={Object.entries(d).map(([slug, a]) => [`${a.name} (${slug})`, a.status, a.priority ? "oui" : "non", a.flag ?? "—", a.sensitive ?? "—"])} />
  )}</View>;
}

function Quotas() {
  return <>
    <p className="note">Consommation de la clé du cockpit. La vue multi-tenant exige une API d'administration (non implémentée).</p>
    <View load={useApi<Usage>("/api/usage")}>{(d) => (
      <>
        <div className="kpis"><Kpi label="Tenant" value={d.tenant} /><Kpi label="Application" value={d.app} /><Kpi label="Plan" value={d.plan} /></div>
        <Table head={["Compteur", "Période", "Utilisé", "Limite"]}
          rows={d.limits.map((l) => [l.counter, l.period, l.used, l.limit ?? "illimité"])} />
      </>)}</View>
  </>;
}

function Playground() {
  const [prompt, setPrompt] = useState("");
  const [out, setOut] = useState<Load<{ text: string; model: string; request_id?: string }> | null>(null);
  return <>
    <p className="note">Appel réel via le BFF (une inférence à la fois sur le VPS, quota décompté).</p>
    <form onSubmit={async (e) => {
      e.preventDefault();
      setOut({ state: "loading" });
      setOut(await api("/api/playground", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt, max_tokens: 128 }) }));
    }}>
      <textarea aria-label="Invite" value={prompt} onChange={(e) => setPrompt(e.target.value)} maxLength={4000} rows={4} />
      <button disabled={!prompt.trim() || out?.state === "loading"}>Envoyer</button>
    </form>
    {out && <View load={out}>{(d) => <div className="answer"><p data-testid="answer">{d.text}</p><small>{d.model} · {d.request_id}</small></div>}</View>}
  </>;
}

type Cred = { id: string; app: string; scopes: string[]; expires_at: string | null; status: string };
type Org = { tenant: string; applications: string[]; credentials: Cred[] };
type Sec = { tenant: string; checks: { id: string; ok: boolean; detail: string }[] };
type AdminJobs = { tenant: string; scope: string; jobs: { id: string; type: string; status: string; priority: number;
  attempts: number; created_at: string; updated_at: string }[] };
type Docs = { tenant: string; documents: { id: string; collection: string; filename: string; mime_type: string;
  size_bytes: number; status: string; created_at: string }[] };
type Audit = { tenant: string; entries: { id: number; actor: string; action: string; target: string | null;
  request_id: string | null; occurred_at: string }[] };
type Config = Record<string, string | number | boolean | string[]>;
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString("fr-FR") : "—");

function Organizations() {
  return <>
    <p className="note">Tenant de la clé du cockpit uniquement (l'API ne permet pas d'en désigner un autre). Gestion : scripts/keys.py.</p>
    <View load={useApi<Org>("/api/organizations")}>{(d) => (
      <>
        <div className="kpis"><Kpi label="Tenant" value={d.tenant} /><Kpi label="Applications" value={d.applications.length} />
          <Kpi label="Clés actives" value={d.credentials.filter((c) => c.status !== "expired").length} /></div>
        <Table head={["Clé", "Application", "Scopes", "Expiration", "État"]}
          rows={d.credentials.map((c) => [c.id, c.app, c.scopes.join(", "), when(c.expires_at),
            <span data-status={c.status}>{c.status}</span>])} />
      </>)}</View>
  </>;
}

function Documents() {
  return <View load={useApi<Docs>("/api/documents")}>{(d) => d.documents.length
    ? <Table head={["Fichier", "Collection", "Type", "Taille (Ko)", "État", "Reçu le"]}
      rows={d.documents.map((x) => [x.filename, x.collection, x.mime_type, (x.size_bytes / 1024).toFixed(1), x.status, when(x.created_at)])} />
    : <p className="state" data-state="empty">Aucun document ingéré pour {d.tenant}.</p>}</View>;
}

function Jobs() {
  return <>
    <View load={useApi<Overview>("/api/overview")}>{(d) => d.metrics
      ? <Table head={["État", "Travaux"]} rows={Object.entries(d.metrics.queue_depth).map(([k, v]) => [k, v])} />
      : <p className="state unavailable">Métriques indisponibles.</p>}</View>
    <h2>Travaux actifs du tenant</h2>
    <View load={useApi<AdminJobs>("/api/jobs")}>{(d) => d.jobs.length
      ? <Table head={["Travail", "Type", "État", "Priorité", "Tentatives", "Créé le"]}
        rows={d.jobs.map((j) => [j.id, j.type, j.status, j.priority, j.attempts, when(j.created_at)])} />
      : <p className="state" data-state="empty">Aucun travail en attente ou en cours pour {d.tenant}.</p>}</View>
  </>;
}

function Security() {
  return <View load={useApi<Sec>("/api/security")}>{(d) => (
    <Table head={["Contrôle", "Résultat", "Détail"]}
      rows={d.checks.map((c) => [c.id, <span className={c.ok ? "ok" : "ko"} data-ok={c.ok}>{c.ok ? "conforme" : "à traiter"}</span>, c.detail])} />
  )}</View>;
}

function AuditScreen() {
  return <>
    <p className="note">Métadonnées uniquement (le détail des événements n'est jamais exposé). Journal immuable en base.</p>
    <View load={useApi<Audit>("/api/audit")}>{(d) => d.entries.length
      ? <Table head={["Date", "Acteur", "Action", "Cible", "Requête"]}
        rows={d.entries.map((e) => [when(e.occurred_at), e.actor, e.action, e.target ?? "—", e.request_id ?? "—"])} />
      : <p className="state" data-state="empty">Aucun événement d'audit pour {d.tenant}.</p>}</View>
  </>;
}

function ConfigScreen() {
  return <>
    <p className="note">Paramètres effectifs non secrets (liste blanche côté passerelle : aucune URL, aucun chemin, aucune clé).</p>
    <View load={useApi<Config>("/api/config")}>{(d) => (
      <Table head={["Paramètre", "Valeur"]}
        rows={Object.entries(d).map(([k, v]) => [k, Array.isArray(v) ? v.join(", ") : typeof v === "boolean" ? (v ? "oui" : "non") : String(v)])} />
    )}</View>
  </>;
}

function Infrastructure() {
  return <View load={useApi<{ qualification: { file: string; data: unknown } | null; budget: { file: string; data: unknown } | null;
    inference: { file: string; data: unknown } | null }>("/api/qualification")}>{(d) => (
    <>
      {[["Budget mémoire", d.budget], ["Mesure d'inférence", d.inference], ["Qualification OVH", d.qualification]].map(([t, v]) => (
        <section key={t as string}><h2>{t as string}</h2>
          {v ? <><small>{(v as { file: string }).file}</small>{json((v as { data: unknown }).data)}</>
            : <p className="state" data-state="empty">Aucune preuve dans state/ (qualification non exécutée sur cet hôte).</p>}
        </section>))}
    </>)}</View>;
}

function Backups() {
  return <View load={useApi<{ archives: { name: string; bytes: number; modified: string; checksum: boolean }[] | null;
    last_restore_test: { file: string; data: unknown } | null }>("/api/backups")}>{(d) => (
    <>
      <h2>Archives</h2>
      {d.archives?.length
        ? <Table head={["Archive", "Taille (Mo)", "Date", "Empreinte"]}
          rows={d.archives.map((a) => [a.name, (a.bytes / 1048576).toFixed(1), a.modified, a.checksum ? "oui" : "NON"])} />
        : <p className="state" data-state="empty">Aucune sauvegarde trouvée.</p>}
      <h2>Dernier test de restauration</h2>
      {d.last_restore_test ? json(d.last_restore_test.data) : <p className="state" data-state="empty">Aucun test de restauration enregistré.</p>}
    </>)}</View>;
}

const SCREENS: [string, string, () => ReactNode][] = [
  ["cockpit", "Cockpit", Cockpit], ["modeles", "Modèles", ModelsScreen], ["applications", "Applications", Applications],
  ["organisations", "Organisations", Organizations],
  ["quotas", "Abonnements et quotas", Quotas], ["playground", "Playground", Playground],
  ["documents", "Documents et RAG", Documents], ["travaux", "File de travaux", Jobs],
  ["infrastructure", "Infrastructure", Infrastructure], ["securite", "Sécurité", Security],
  ["audit", "Audit", AuditScreen], ["sauvegardes", "Sauvegardes", Backups],
  ["configuration", "Configuration", ConfigScreen],
];

function Login({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [err, setErr] = useState("");
  return <form className="login" onSubmit={async (e) => {
    e.preventDefault();
    const r = await fetch("/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token }) });
    if (r.ok) onDone(); else setErr("Jeton refusé.");
  }}>
    <h1>DSIG AI Gateway</h1>
    <label>Jeton opérateur<input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} /></label>
    <button>Se connecter</button>
    {err && <p className="state denied" role="alert">{err}</p>}
  </form>;
}

function App() {
  const [screen, setScreen] = useState(() => location.hash.slice(1) || "cockpit");
  const [authed, setAuthed] = useState<boolean | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const navigating = useRef(false);
  useEffect(() => { fetch("/auth/session").then((r) => setAuthed(r.ok), () => setAuthed(false)); }, []);
  useEffect(() => {
    const navigate = () => {
      navigating.current = true;
      setScreen(location.hash.slice(1) || "cockpit");
    };
    addEventListener("hashchange", navigate);
    return () => removeEventListener("hashchange", navigate);
  }, []);
  useEffect(() => {
    if (authed && navigating.current) {
      navigating.current = false;
      heading.current?.focus();
    }
  }, [screen, authed]);
  if (authed === null) return <p className="state">Chargement…</p>;
  if (!authed) return <Login onDone={() => setAuthed(true)} />;
  const current = SCREENS.find(([id]) => id === screen) ?? SCREENS[0]!;
  const Screen = current[2];
  return <div className="layout">
    <a className="skip-link" href="#cockpit-content" onClick={(event) => {
      event.preventDefault();
      document.getElementById("cockpit-content")?.focus();
    }}>Aller au contenu</a>
    <nav aria-label="Navigation principale"><div className="brand">DSIG <span>AI Gateway</span></div>
      {SCREENS.map(([id, label]) => <a key={id} href={`#${id}`} aria-current={id === current[0] ? "page" : undefined}>{label}</a>)}
    </nav>
    <main id="cockpit-content" tabIndex={-1}>
      <h1 className="screen-title" tabIndex={-1} ref={heading}>{current[1]}</h1>
      <Screen key={current[0]} />
    </main>
  </div>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
