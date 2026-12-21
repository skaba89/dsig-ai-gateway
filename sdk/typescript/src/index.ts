/**
 * Client TypeScript de la DSIG AI Gateway — CÔTÉ SERVEUR UNIQUEMENT.
 *
 * La clé d'accès ne doit jamais atteindre un navigateur : ce client refuse de
 * s'instancier quand `window` existe. Un frontend appelle son propre backend,
 * qui appelle la passerelle.
 *
 * Politique de nouvelle tentative :
 * - 429 de débit et 503 : rien n'a été traité ; attente Retry-After (bornée).
 * - Erreur réseau avant réponse : nouvelle tentative pour les appels idempotents
 *   seulement (GET, DELETE, travaux avec clé d'idempotence, ingestion RAG).
 * - 429 `quota_exceeded` et autres 4xx : jamais réessayés.
 */
import type {
  AdminDocumentList, AdminJobList, AuditList, ChatResponse, ConfigView, DeleteResult, DocumentAnalysis, IngestResult, JobType, JobView,
  ModelList, OcrResult, OrganizationView, QualityDecisionCreate, QualityDecisionView, QualityDossier,
  QualityDossierCreate, QualityDossierHistory, RagAnswer, SecurityView, StructuredRequest, StructuredResponse, UsageView,
} from "./types.js";

export type * from "./types.js";
export const VERSION = "0.5.0";
export const TERMINAL_JOB_STATUSES = new Set(["succeeded", "cancelled", "dead_lettered"]);

export class GatewayError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly requestId: string | null = null,
    readonly retryAfter: number | null = null,
  ) {
    super(`${status} ${code}: ${message} (request_id=${requestId})`);
    this.name = new.target.name;
  }
}
export class AuthenticationError extends GatewayError {}
export class PermissionDeniedError extends GatewayError {}
export class QuotaExceededError extends GatewayError {}
export class RateLimitedError extends GatewayError {}
export class UnavailableError extends GatewayError {}
export class InvalidRequestError extends GatewayError {}
/** Délai dépassé ou réseau indisponible (pas de réponse HTTP). */
export class TransportError extends Error {
  constructor(message: string, readonly cause?: unknown) {
    super(message);
    this.name = "TransportError";
  }
}
export class DeadlineExceededError extends TransportError {
  constructor(operation: string) {
    super(`délai dépassé pour ${operation}`);
    this.name = "DeadlineExceededError";
  }
}

export interface ClientOptions {
  baseUrl: string;
  apiKey: string;
  timeoutMs?: number;
  maxRetries?: number;
  maxRetryWaitMs?: number;
  /** Injectable pour les tests ou un proxy d'entreprise. */
  fetch?: typeof fetch;
}

interface CallOptions {
  idempotent: boolean;
  requestId?: string;
  json?: unknown;
  form?: FormData;
  deadline?: number;
}

function parseRetryAfter(v: string | null): number | null {
  if (!v) return null;
  const s = Number(v);
  if (Number.isFinite(s)) return Math.max(0, s);
  const t = Date.parse(v);
  return Number.isNaN(t) ? null : Math.max(0, (t - Date.now()) / 1000);
}

async function toError(r: Response): Promise<GatewayError> {
  let err: { code?: string; message?: string; request_id?: string } = {};
  try {
    err = ((await r.json()) as { error?: typeof err }).error ?? {};
  } catch {
    /* corps non JSON */
  }
  const code = err.code ?? "http_error";
  const args = [r.status, code, err.message ?? "", err.request_id ?? r.headers.get("X-Request-ID"),
    parseRetryAfter(r.headers.get("Retry-After"))] as const;
  if (r.status === 401) return new AuthenticationError(...args);
  if (r.status === 403) return new PermissionDeniedError(...args);
  if (r.status === 429) return code === "quota_exceeded" ? new QuotaExceededError(...args) : new RateLimitedError(...args);
  if (r.status === 503) return new UnavailableError(...args);
  if (r.status >= 400 && r.status < 500) return new InvalidRequestError(...args);
  return new GatewayError(...args);
}

const sleep = (ms: number) => new Promise<void>((res) => setTimeout(res, Math.ceil(ms)));
const MAX_TIMEOUT_MS = 2_147_483_647;

function validateTimeout(ms: number, min: number): void {
  if (!Number.isFinite(ms) || ms < min || ms > MAX_TIMEOUT_MS) {
    throw new RangeError(`délai hors de l'intervalle [${min}, ${MAX_TIMEOUT_MS}] ms`);
  }
}

function remaining(deadline: number, operation: string): number {
  const ms = deadline - performance.now();
  if (ms <= 0) throw new DeadlineExceededError(operation);
  return ms;
}

async function waitWithin(delayMs: number, deadline: number, operation: string): Promise<void> {
  const budgetMs = remaining(deadline, operation);
  if (delayMs >= budgetMs) {
    // Node truncates fractional timer delays. An early timer must never start another HTTP call.
    await sleep(Math.ceil(budgetMs));
    throw new DeadlineExceededError(operation);
  }
  await sleep(delayMs);
}

export class GatewayClient {
  private readonly baseUrl: string;
  private readonly apiKey: string;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;
  private readonly maxRetryWaitMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor(opts: ClientOptions) {
    if (typeof (globalThis as { window?: unknown }).window !== "undefined") {
      throw new Error("GatewayClient est réservé au serveur : la clé ne doit jamais atteindre un navigateur");
    }
    if (!opts.apiKey || opts.apiKey.length < 32) throw new Error("clé d'accès absente ou invalide");
    this.baseUrl = opts.baseUrl.replace(/\/+$/, "");
    this.apiKey = opts.apiKey;
    this.timeoutMs = opts.timeoutMs ?? 240_000;
    this.maxRetries = Math.max(0, opts.maxRetries ?? 3);
    this.maxRetryWaitMs = opts.maxRetryWaitMs ?? 60_000;
    validateTimeout(this.timeoutMs, 1);
    validateTimeout(this.maxRetryWaitMs, 0);
    if (!Number.isSafeInteger(this.maxRetries)) throw new RangeError("maxRetries doit être un entier");
    this.fetchImpl = opts.fetch ?? fetch;
  }

  static fromEnv(extra: Partial<ClientOptions> = {}): GatewayClient {
    const baseUrl = process.env.DSIG_GATEWAY_URL;
    const apiKey = process.env.DSIG_GATEWAY_KEY;
    if (!baseUrl || !apiKey) throw new Error("DSIG_GATEWAY_URL et DSIG_GATEWAY_KEY requis");
    return new GatewayClient({ baseUrl, apiKey, ...extra });
  }

  private wait(attempt: number, hintS: number | null, deadline: number, operation: string): Promise<void> {
    const delay = Math.min(hintS !== null ? hintS * 1000 : 2 ** attempt * 1000, this.maxRetryWaitMs);
    return waitWithin(delay, deadline, operation);
  }

  private async call<T>(method: string, path: string, o: CallOptions): Promise<T> {
    const deadline = Math.min(o.deadline ?? Infinity, performance.now() + this.timeoutMs);
    const operation = `${method} ${path}`;
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.apiKey}`,
      "User-Agent": `dsig-gateway-typescript/${VERSION}`,
    };
    if (o.requestId) headers["X-Request-ID"] = o.requestId;
    let body: string | FormData | undefined;
    if (o.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(o.json);
    } else if (o.form) {
      body = o.form;
    }
    for (let attempt = 0; ; attempt++) {
      const last = attempt >= this.maxRetries;
      const budget = remaining(deadline, operation);
      const controller = new AbortController();
      let timer: ReturnType<typeof setTimeout> | undefined;
      const expired = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          const error = new DeadlineExceededError(operation);
          controller.abort(error);
          reject(error);
        }, Math.ceil(budget));
      });
      let result: { ok: true; value: T } | { ok: false; error: GatewayError };
      try {
        const request = async (): Promise<typeof result> => {
          const r = await this.fetchImpl(this.baseUrl + path, {
            method, headers, body, signal: controller.signal, redirect: "manual",
          });
          return r.ok ? { ok: true, value: (await r.json()) as T } : { ok: false, error: await toError(r) };
        };
        // Une réponse reçue avant l'expiration est toujours rendue, même si
        // l'échéance tombe juste après : la passerelle l'a traitée et facturée.
        result = await Promise.race([request(), expired]);
      } catch (e) {
        if (e instanceof DeadlineExceededError || e instanceof SyntaxError) throw e;
        remaining(deadline, operation);
        if (last || !o.idempotent) throw new TransportError(`${operation} : ${String(e)}`, e);
        await this.wait(attempt, null, deadline, operation);
        continue;
      } finally {
        clearTimeout(timer);
      }
      if (result.ok) return result.value;
      const err = result.error;
      if ((err instanceof RateLimitedError || err instanceof UnavailableError) && !last) {
        await this.wait(attempt, err.retryAfter, deadline, operation);
        continue;
      }
      throw err;
    }
  }

  chat(prompt: string, o: { maxTokens?: number; model?: string; requestId?: string } = {}): Promise<ChatResponse> {
    const json: Record<string, unknown> = { prompt, max_tokens: o.maxTokens ?? 128 };
    if (o.model) json.model = o.model;
    return this.call("POST", "/v1/chat", { idempotent: false, requestId: o.requestId, json });
  }

  /** Sortie JSON conforme au schéma admis, ou erreur (jamais réparée). */
  structured(request: StructuredRequest, o: { requestId?: string } = {}): Promise<StructuredResponse> {
    return this.call("POST", "/v1/structured", { idempotent: false, requestId: o.requestId, json: request });
  }

  /** Server-side SSE, no retries. Abort or close the iterator to stop generation. */
  async *chatStream(prompt: string, o: { maxTokens?: number; model?: string; requestId?: string;
    signal?: AbortSignal } = {}): AsyncGenerator<{ event: "delta" | "done" | "error"; data: Record<string, unknown> }> {
    const controller = new AbortController();
    const abort = () => controller.abort(o.signal?.reason);
    if (o.signal?.aborted) abort();
    o.signal?.addEventListener("abort", abort, { once: true });
    const timer = setTimeout(() => controller.abort(new DeadlineExceededError("POST /v1/chat/stream")), this.timeoutMs);
    const headers: Record<string, string> = { Authorization: `Bearer ${this.apiKey}`,
      "Content-Type": "application/json", Accept: "text/event-stream" };
    if (o.requestId) headers["X-Request-ID"] = o.requestId;
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    try {
      const r = await this.fetchImpl(this.baseUrl + "/v1/chat/stream", { method: "POST", headers,
        body: JSON.stringify({ prompt, max_tokens: o.maxTokens ?? 128, ...(o.model ? { model: o.model } : {}) }),
        redirect: "manual", signal: controller.signal });
      if (!r.ok) throw await toError(r);
      if (!r.body || !r.headers.get("content-type")?.startsWith("text/event-stream")) {
        throw new UnavailableError(503, "invalid_stream", "");
      }
      reader = r.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        let match = /\r?\n\r?\n/.exec(buffer);
        while (match) {
          const frame = buffer.slice(0, match.index);
          buffer = buffer.slice(match.index + match[0].length);
          let event = "";
          const lines: string[] = [];
          for (const line of frame.split(/\r?\n/)) {
            if (line.startsWith("event:")) event = line.slice(6).trim();
            if (line.startsWith("data:")) lines.push(line.slice(5).trimStart());
          }
          if (lines.length) {
            if (event !== "delta" && event !== "done" && event !== "error") {
              throw new UnavailableError(503, "invalid_stream", "");
            }
            const data = JSON.parse(lines.join("\n"));
            if (!data || typeof data !== "object" || Array.isArray(data)) {
              throw new UnavailableError(503, "invalid_stream", "");
            }
            yield { event, data };
            if (event !== "delta") return;
          }
          match = /\r?\n\r?\n/.exec(buffer);
        }
        if (done) throw new UnavailableError(503, "incomplete_stream", "");
      }
    } finally {
      clearTimeout(timer);
      o.signal?.removeEventListener("abort", abort);
      controller.abort();
      await reader?.cancel().catch(() => undefined);
    }
  }

  models(): Promise<ModelList> {
    return this.call("GET", "/v1/models", { idempotent: true });
  }

  usage(): Promise<UsageView> {
    return this.call("GET", "/v1/usage", { idempotent: true });
  }

  // Administration en lecture (V21, scope admin:read, tenant appelant uniquement).
  adminOrganization(): Promise<OrganizationView> {
    return this.call("GET", "/v1/admin/organization", { idempotent: true });
  }

  adminSecurity(): Promise<SecurityView> {
    return this.call("GET", "/v1/admin/security", { idempotent: true });
  }

  adminConfig(): Promise<ConfigView> {
    return this.call("GET", "/v1/admin/config", { idempotent: true });
  }

  adminJobs(): Promise<AdminJobList> {
    return this.call("GET", "/v1/admin/jobs", { idempotent: true });
  }

  adminDocuments(limit = 50): Promise<AdminDocumentList> {
    return this.call("GET", `/v1/admin/documents?limit=${Math.trunc(limit)}`, { idempotent: true });
  }

  adminAudit(limit = 100): Promise<AuditList> {
    return this.call("GET", `/v1/admin/audit?limit=${Math.trunc(limit)}`, { idempotent: true });
  }

  qualitySubmit(json: QualityDossierCreate, requestId?: string): Promise<QualityDossier> {
    return this.call("POST", "/v1/quality/dossiers", { idempotent: true, requestId, json });
  }

  qualityDossier(dossierId: string): Promise<QualityDossier> {
    return this.call("GET", `/v1/quality/dossiers/${encodeURIComponent(dossierId)}`, { idempotent: true });
  }

  qualityDecide(dossierId: string, json: QualityDecisionCreate, requestId?: string): Promise<QualityDecisionView> {
    return this.call("POST", `/v1/quality/dossiers/${encodeURIComponent(dossierId)}/decision`,
      { idempotent: true, requestId, json });
  }

  qualityHistory(dossierId: string): Promise<QualityDossierHistory> {
    return this.call("GET", `/v1/quality/dossiers/${encodeURIComponent(dossierId)}/history`, { idempotent: true });
  }

  submitJob(type: JobType, payload: Record<string, unknown>,
    o: { priority?: number; idempotencyKey?: string; requestId?: string; timeoutMs?: number } = {}): Promise<JobView> {
    let deadline: number | undefined;
    if (o.timeoutMs !== undefined) {
      validateTimeout(o.timeoutMs, 1);
      deadline = performance.now() + o.timeoutMs;
    }
    // Clé d'idempotence par défaut : une nouvelle tentative ne crée jamais de doublon.
    const idempotency_key = o.idempotencyKey ?? crypto.randomUUID().replaceAll("-", "");
    return this.call("POST", "/v1/jobs", {
      idempotent: true, requestId: o.requestId, deadline,
      json: { type, payload, priority: o.priority ?? 5, idempotency_key },
    });
  }

  job(id: string): Promise<JobView> {
    return this.getJob(id);
  }

  private getJob(id: string, deadline?: number): Promise<JobView> {
    return this.call("GET", `/v1/jobs/${encodeURIComponent(id)}`, { idempotent: true, deadline });
  }

  cancelJob(id: string): Promise<JobView> {
    return this.call("DELETE", `/v1/jobs/${encodeURIComponent(id)}`, { idempotent: true });
  }

  async waitJob(id: string, timeoutMs = 600_000, pollMs = 2_000): Promise<JobView> {
    validateTimeout(timeoutMs, 1);
    validateTimeout(pollMs, 0);
    const deadline = performance.now() + timeoutMs;
    for (;;) {
      const j = await this.getJob(id, deadline);
      if (TERMINAL_JOB_STATUSES.has(j.status)) return j;
      await waitWithin(pollMs, deadline, `le travail ${id}`);
      pollMs = Math.min(pollMs * 1.5, 15_000);
    }
  }

  extract(filename: string, data: Uint8Array<ArrayBuffer>): Promise<OcrResult> {
    const form = new FormData();
    form.append("file", new Blob([data]), filename);
    return this.call("POST", "/v1/documents/extract", { idempotent: false, form });
  }

  /** V23 : type et champs PROPOSÉS (règles déterministes) ; à valider par un humain. */
  analyze(filename: string, data: Uint8Array<ArrayBuffer>): Promise<DocumentAnalysis> {
    const form = new FormData();
    form.append("file", new Blob([data]), filename);
    return this.call("POST", "/v1/documents/analyze", { idempotent: false, form });
  }

  ragIngest(filename: string, data: Uint8Array<ArrayBuffer>, collection = "default"): Promise<IngestResult> {
    const form = new FormData();
    form.append("file", new Blob([data]), filename);
    form.append("collection", collection);
    // Idempotent côté passerelle (déduplication par empreinte du contenu).
    return this.call("POST", "/v1/rag/documents", { idempotent: true, form });
  }

  /** `grounded === false` dans la réponse : ne pas présenter le texte comme vérifié. */
  ragQuery(question: string, o: { collection?: string; topK?: number; requestId?: string;
    mode?: "vector" | "hybrid" } = {}): Promise<RagAnswer> {
    return this.call("POST", "/v1/rag/query", {
      idempotent: false, requestId: o.requestId,
      json: { question, collection: o.collection ?? "default", top_k: o.topK ?? 4, mode: o.mode ?? "vector" },
    });
  }

  /** Suppression effective du document, de ses fragments et vecteurs (V24). */
  ragDelete(documentId: string): Promise<DeleteResult> {
    return this.call("DELETE", `/v1/rag/documents/${encodeURIComponent(documentId)}`, { idempotent: true });
  }
}

/** Opérations couvertes, comparées à docs/openapi.json par le test de contrat. */
export const OPERATIONS: Record<string, keyof GatewayClient> = {
  "POST /v1/chat": "chat", "POST /v1/chat/stream": "chatStream", "POST /v1/structured": "structured", "GET /v1/models": "models", "GET /v1/usage": "usage",
  "POST /v1/jobs": "submitJob", "GET /v1/jobs/{job_id}": "job", "DELETE /v1/jobs/{job_id}": "cancelJob",
  "POST /v1/documents/extract": "extract", "POST /v1/documents/analyze": "analyze", "POST /v1/rag/documents": "ragIngest", "POST /v1/rag/query": "ragQuery", "DELETE /v1/rag/documents/{document_id}": "ragDelete",
  "GET /v1/admin/organization": "adminOrganization", "GET /v1/admin/security": "adminSecurity",
  "GET /v1/admin/config": "adminConfig", "GET /v1/admin/jobs": "adminJobs",
  "GET /v1/admin/documents": "adminDocuments", "GET /v1/admin/audit": "adminAudit",
  "POST /v1/quality/dossiers": "qualitySubmit", "GET /v1/quality/dossiers/{dossier_id}": "qualityDossier",
  "POST /v1/quality/dossiers/{dossier_id}/decision": "qualityDecide",
  "GET /v1/quality/dossiers/{dossier_id}/history": "qualityHistory",
};
