/**
 * BFF du cockpit (V14). Seul processus à détenir la clé de la passerelle.
 *
 * - Écoute 127.0.0.1 uniquement (accès par tunnel SSH ou derrière un proxy décidé par DSIG).
 * - Clé de la passerelle lue dans GATEWAY_KEY_FILE ; jamais renvoyée au navigateur.
 * - Accès opérateur : jeton lu dans COCKPIT_TOKEN_FILE, échangé contre un cookie de session
 *   HttpOnly + SameSite=Strict (aléatoire, en mémoire, 8 h).
 * - Aucune donnée inventée : un écran dont la source est absente répond 501 avec la raison.
 * Variables : GATEWAY_URL, GATEWAY_KEY_FILE, COCKPIT_TOKEN_FILE, COCKPIT_PORT, STATE_DIR,
 *             BACKUP_DIR, CATALOG_FILE, STATIC_DIR.
 */
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { randomBytes, timingSafeEqual } from "node:crypto";
import { readFileSync, readdirSync, statSync, existsSync } from "node:fs";
import { extname, join, resolve } from "node:path";

const env = (k: string, d?: string) => {
  const v = process.env[k] ?? d;
  if (v === undefined) throw new Error(`${k} requis`);
  return v;
};
const GATEWAY_URL = env("GATEWAY_URL", "http://127.0.0.1:18080").replace(/\/+$/, "");
const KEY = readFileSync(env("GATEWAY_KEY_FILE"), "utf-8").trim();
const TOKEN = readFileSync(env("COCKPIT_TOKEN_FILE"), "utf-8").trim();
if (TOKEN.length < 24) throw new Error("jeton opérateur trop court (24 caractères minimum)");
const PORT = Number(env("COCKPIT_PORT", "18090"));
const STATE_DIR = resolve(env("STATE_DIR", "../state"));
const BACKUP_DIR = resolve(env("BACKUP_DIR", "../backups"));
const CATALOG_FILE = resolve(env("CATALOG_FILE", "../sdk/python/dsig_gateway/integrations/catalog.json"));
const STATIC_DIR = resolve(env("STATIC_DIR", "dist"));
const SESSION_MS = 8 * 3600_000;
const sessions = new Map<string, number>();

const SECURITY_HEADERS: Record<string, string> = {
  "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    + "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",
};

function send(res: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}) {
  res.writeHead(status, { ...SECURITY_HEADERS, "Content-Type": "application/json; charset=utf-8", ...headers });
  res.end(JSON.stringify(body));
}

const unavailable = (res: ServerResponse, reason: string) => send(res, 501, { unavailable: reason });

function sessionOf(req: IncomingMessage): boolean {
  const m = /(?:^|;\s*)dsig_cockpit=([A-Za-z0-9_-]{43})/.exec(req.headers.cookie ?? "");
  const exp = m?.[1] ? sessions.get(m[1]) : undefined;
  return exp !== undefined && exp > Date.now();
}

function sameToken(given: string): boolean {
  const a = Buffer.from(given), b = Buffer.from(TOKEN);
  return a.length === b.length && timingSafeEqual(a, b);
}

async function readBody(req: IncomingMessage, max = 64 * 1024): Promise<string> {
  let size = 0;
  const chunks: Buffer[] = [];
  for await (const c of req) {
    size += (c as Buffer).length;
    if (size > max) throw new Error("corps trop volumineux");
    chunks.push(c as Buffer);
  }
  return Buffer.concat(chunks).toString("utf-8");
}

async function gateway(path: string, init: RequestInit = {}): Promise<{ status: number; body: unknown }> {
  try {
    const r = await fetch(GATEWAY_URL + path, {
      ...init,
      headers: { Authorization: `Bearer ${KEY}`, "Content-Type": "application/json" },
      signal: AbortSignal.timeout(path === "/v1/chat" ? 120_000 : 5_000),
    });
    const text = await r.text();
    let body: unknown = text;
    try { body = JSON.parse(text); } catch { /* texte (métriques) */ }
    return { status: r.status, body };
  } catch {
    return { status: 502, body: { error: { code: "gateway_unreachable", message: "passerelle injoignable" } } };
  }
}

// Composant absent du profil (Ultra-Lite sans base ni file) : écran « indisponible », pas une erreur.
const ABSENT: Record<string, string> = {
  database_unavailable: "base PostgreSQL absente (profil Ultra-Lite) : documents et audit exigent le profil Enterprise",
  queue_unavailable: "file de travaux (Valkey) non configurée sur cette passerelle",
  tenant_not_provisioned: "tenant de la clé du cockpit absent de la base",
};

async function admin(res: ServerResponse, path: string) {
  const r = await gateway(path);
  const code = (r.body as { error?: { code?: string } })?.error?.code ?? "";
  if (r.status === 403 && code === "forbidden") return unavailable(res, "la clé du cockpit n'a pas le scope admin:read");
  if ((r.status === 503 || r.status === 403) && ABSENT[code]) return unavailable(res, ABSENT[code]);
  send(res, r.status, r.body);
}

/** Métriques Prometheus (texte) → séries agrégées par nom et étiquettes. */
function parseMetrics(text: string) {
  const out: { name: string; labels: Record<string, string>; value: number }[] = [];
  for (const line of text.split("\n")) {
    if (!line || line.startsWith("#")) continue;
    const m = /^([a-zA-Z_:][\w:]*)(?:\{(.*)\})?\s+(\S+)/.exec(line);
    if (!m?.[1] || m[3] === undefined) continue;
    const labels: Record<string, string> = {};
    for (const l of (m[2] ?? "").matchAll(/(\w+)="((?:[^"\\]|\\.)*)"/g)) labels[l[1]!] = l[2]!;
    out.push({ name: m[1], labels, value: Number(m[3]) });
  }
  return out;
}

function summarize(series: ReturnType<typeof parseMetrics>) {
  const sum = (name: string, f: (l: Record<string, string>) => boolean = () => true) =>
    series.filter((s) => s.name === name && f(s.labels)).reduce((a, s) => a + s.value, 0);
  const by = (name: string, label: string) => {
    const r: Record<string, number> = {};
    for (const s of series.filter((x) => x.name === name)) r[s.labels[label] ?? "?"] = (r[s.labels[label] ?? "?"] ?? 0) + s.value;
    return r;
  };
  return {
    http_requests: sum("dsig_http_requests_total"),
    http_5xx: sum("dsig_http_requests_total", (l) => (l.status ?? "").startsWith("5")),
    inference_by_outcome: by("dsig_inference_total", "outcome"),
    tokens_by_direction: by("dsig_tokens_total", "direction"),
    quota_rejections: sum("dsig_quota_rejections_total"),
    queue_depth: by("dsig_queue_depth", "state"),
    breakers_open: series.filter((s) => s.name === "dsig_model_breaker_open" && s.value > 0).map((s) => s.labels.model),
  };
}

function latestJson(prefix: string): { file: string; data: unknown } | null {
  if (!existsSync(STATE_DIR)) return null;
  const f = readdirSync(STATE_DIR).filter((n) => n.startsWith(prefix) && n.endsWith(".json")).sort().at(-1);
  return f ? { file: f, data: JSON.parse(readFileSync(join(STATE_DIR, f), "utf-8")) } : null;
}

const API: Record<string, (req: IncomingMessage, res: ServerResponse) => Promise<void> | void> = {
  "GET /api/overview": async (_q, res) => {
    const [ready, metrics] = await Promise.all([gateway("/readyz"), gateway("/metrics")]);
    if (ready.status === 502) return send(res, 502, ready.body);
    const m = metrics.status === 200 && typeof metrics.body === "string" ? summarize(parseMetrics(metrics.body)) : null;
    send(res, 200, { readiness: ready.body, metrics: m, metrics_status: metrics.status });
  },
  "GET /api/models": async (_q, res) => { const r = await gateway("/v1/models"); send(res, r.status, r.body); },
  "GET /api/usage": async (_q, res) => { const r = await gateway("/v1/usage"); send(res, r.status, r.body); },
  "GET /api/catalog": (_q, res) => existsSync(CATALOG_FILE)
    ? send(res, 200, JSON.parse(readFileSync(CATALOG_FILE, "utf-8")).apps)
    : unavailable(res, `catalogue des applications absent (${CATALOG_FILE})`),
  "GET /api/backups": (_q, res) => {
    const archives = existsSync(BACKUP_DIR)
      ? readdirSync(BACKUP_DIR).filter((n) => /\.tar(\.gz|\.age)?$/.test(n)).sort().reverse().map((n) => {
        const s = statSync(join(BACKUP_DIR, n));
        return { name: n, bytes: s.size, modified: s.mtime.toISOString(), checksum: existsSync(join(BACKUP_DIR, `${n}.sha256`)) };
      })
      : null;
    send(res, 200, { archives, last_restore_test: latestJson("restore-") });
  },
  "GET /api/qualification": (_q, res) =>
    send(res, 200, { qualification: latestJson("ovh-qualification-"), budget: latestJson("budget-"),
      inference: latestJson("inference-") }),
  "POST /api/playground": async (req, res) => {
    let body: { prompt?: unknown; max_tokens?: unknown };
    try { body = JSON.parse(await readBody(req)); } catch { return send(res, 400, { error: { code: "invalid_json" } }); }
    if (typeof body.prompt !== "string" || !body.prompt.trim() || body.prompt.length > 4000) {
      return send(res, 400, { error: { code: "invalid_prompt" } });
    }
    const max = typeof body.max_tokens === "number" ? Math.min(Math.max(1, body.max_tokens), 256) : 128;
    const r = await gateway("/v1/chat", { method: "POST", body: JSON.stringify({ prompt: body.prompt, max_tokens: max }) });
    send(res, r.status, r.body);
  },
  // V21 : API d'administration de la passerelle (scope admin:read, tenant de la clé du cockpit).
  "GET /api/organizations": (_q, res) => admin(res, "/v1/admin/organization"),
  "GET /api/documents": (_q, res) => admin(res, "/v1/admin/documents?limit=100"),
  "GET /api/jobs": (_q, res) => admin(res, "/v1/admin/jobs"),
  "GET /api/security": (_q, res) => admin(res, "/v1/admin/security"),
  "GET /api/audit": (_q, res) => admin(res, "/v1/admin/audit?limit=200"),
  "GET /api/config": (_q, res) => admin(res, "/v1/admin/config"),
};

function serveStatic(path: string, res: ServerResponse) {
  const types: Record<string, string> = { ".html": "text/html; charset=utf-8", ".js": "text/javascript",
    ".css": "text/css", ".svg": "image/svg+xml" };
  let file = resolve(STATIC_DIR, "." + (path === "/" ? "/index.html" : path));
  if (!file.startsWith(STATIC_DIR) || !existsSync(file) || statSync(file).isDirectory()) file = join(STATIC_DIR, "index.html");
  res.writeHead(200, { ...SECURITY_HEADERS, "Content-Type": types[extname(file)] ?? "application/octet-stream" });
  res.end(readFileSync(file));
}

createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://cockpit");
  const route = `${req.method} ${url.pathname}`;
  try {
    if (route === "POST /auth/login") {
      let token = "";
      try { token = String(JSON.parse(await readBody(req, 1024)).token ?? ""); } catch { /* vide */ }
      if (!sameToken(token)) return send(res, 401, { error: { code: "access_denied" } });
      const id = randomBytes(32).toString("base64url");
      sessions.set(id, Date.now() + SESSION_MS);
      return send(res, 200, { ok: true }, { "Set-Cookie": `dsig_cockpit=${id}; HttpOnly; SameSite=Strict; Path=/; Max-Age=${SESSION_MS / 1000}` });
    }
    if (route === "GET /auth/session") return send(res, sessionOf(req) ? 200 : 401, { authenticated: sessionOf(req) });
    if (url.pathname.startsWith("/api/")) {
      if (!sessionOf(req)) return send(res, 401, { error: { code: "access_denied" } });
      const h = API[route];
      return h ? await h(req, res) : send(res, 404, { error: { code: "not_found" } });
    }
    if (req.method === "GET") return serveStatic(url.pathname, res);
    send(res, 405, { error: { code: "method_not_allowed" } });
  } catch {
    send(res, 500, { error: { code: "cockpit_error" } });
  }
}).listen(PORT, "127.0.0.1", () => console.log(`cockpit sur http://127.0.0.1:${PORT}`));
