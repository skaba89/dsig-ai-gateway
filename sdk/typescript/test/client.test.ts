import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  AuthenticationError, DeadlineExceededError, GatewayClient, GatewayError, InvalidRequestError, OPERATIONS, PermissionDeniedError,
  QuotaExceededError, RateLimitedError, TransportError, UnavailableError,
} from "../src/index.js";

const KEY = "k".repeat(48);
type Handler = (url: string, init: RequestInit) => Response | Promise<Response>;

function client(h: Handler, maxRetries = 3) {
  const f = (async (u: string | URL | Request, init?: RequestInit) => h(String(u), init ?? {})) as typeof fetch;
  return new GatewayClient({ baseUrl: "http://gw/", apiKey: KEY, fetch: f, maxRetries, maxRetryWaitMs: 0 });
}
const err = (status: number, code: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ error: { code, message: "m", request_id: "r9" } }), { status, headers });
const ok = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

test("chat : bearer, user-agent, request id, corps conforme", async () => {
  const r = await client((url, init) => {
    const h = init.headers as Record<string, string>;
    assert.equal(url, "http://gw/v1/chat");
    assert.equal(h.Authorization, `Bearer ${KEY}`);
    assert.match(h["User-Agent"] ?? "", /^dsig-gateway-typescript\//);
    assert.equal(h["X-Request-ID"], "kora-req-000001");
    assert.deepEqual(JSON.parse(String(init.body)), { prompt: "2+2", max_tokens: 128, model: "qwen3:1.7b" });
    return ok({ text: "4", model: "qwen3:1.7b", request_id: "kora-req-000001" });
  }).chat("2+2", { model: "qwen3:1.7b", requestId: "kora-req-000001" });
  assert.equal(r.text, "4");
});

test("429 de débit réessayé puis succès", async () => {
  let n = 0;
  const r = await client(() => (++n < 3 ? err(429, "rate_limited", { "Retry-After": "0" }) : ok({ text: "ok", model: "m" })))
    .chat("x");
  assert.equal(r.text, "ok");
  assert.equal(n, 3);
});

test("redirection refusée avant transfert du document", async () => {
  let calls = 0;
  const c = client((_url, init) => {
    calls++;
    assert.equal(init.redirect, "manual");
    return new Response(null, { status: 307, headers: { Location: "https://other.invalid/documents" } });
  });
  await assert.rejects(c.chat("fixture synthétique"), (error: unknown) =>
    error instanceof GatewayError && error.status === 307);
  assert.equal(calls, 1);
});

test("quota_exceeded jamais réessayé, Retry-After exposé", async () => {
  let n = 0;
  await assert.rejects(client(() => (n++, err(429, "quota_exceeded", { "Retry-After": "3600" }))).chat("x"),
    (e: unknown) => e instanceof QuotaExceededError && e.retryAfter === 3600 && e.requestId === "r9");
  assert.equal(n, 1);
});

test("503 : tentatives bornées puis erreur typée", async () => {
  let n = 0;
  await assert.rejects(client(() => (n++, err(503, "no_model_available")), 2).models(), UnavailableError);
  assert.equal(n, 3);
});

test("4xx typés et non réessayés", async () => {
  for (const [status, cls] of [[401, AuthenticationError], [403, PermissionDeniedError], [422, InvalidRequestError]] as const) {
    let n = 0;
    await assert.rejects(client(() => (n++, err(status, "x"))).chat("x"), cls);
    assert.equal(n, 1);
  }
  await assert.rejects(client(() => err(429, "busy"), 0).chat("x"), RateLimitedError);
});

test("erreur réseau : chat non réessayé, appels idempotents réessayés", async () => {
  const calls = { chat: 0, job: 0 };
  const c = client((url) => {
    const k = url.endsWith("/v1/chat") ? "chat" : "job";
    if (++calls[k] === 1) throw new Error("réseau");
    return ok({ text: "ok", model: "m", id: "j1", status: "queued" });
  });
  await assert.rejects(c.chat("x"), TransportError);
  assert.equal((await c.job("j1")).status, "queued");
  assert.deepEqual(calls, { chat: 1, job: 2 });
});

test("travaux : clé d'idempotence toujours présente", async () => {
  const seen: Record<string, unknown>[] = [];
  const c = client((_u, init) => (seen.push(JSON.parse(String(init.body))), ok({ id: "j1", status: "queued" }, 202)));
  await c.submitJob("ocr", { a: 1 });
  await c.submitJob("ocr", { a: 1 }, { idempotencyKey: "facture-2026-0001" });
  assert.ok(String(seen[0]?.idempotency_key).length >= 8);
  assert.equal(seen[1]?.idempotency_key, "facture-2026-0001");
});

test("attente du travail : un échec transitoire peut être suivi d'un succès", async () => {
  const statuses = ["failed", "queued", "succeeded"];
  const result = await client(() => ok({ id: "j1", status: statuses.shift() })).waitJob("j1", 1_000, 0);
  assert.equal(result.status, "succeeded");
  assert.deepEqual(statuses, []);
});

test("délai d'attente global : couvre la pause entre deux lectures", async () => {
  let calls = 0;
  const c = client(() => {
    calls++;
    return ok({ id: "j1", status: "queued" });
  });
  await assert.rejects(c.waitJob("j1", 40, 5_000), DeadlineExceededError);
  assert.equal(calls, 1);
});

test("budget de requête : Retry-After ne lance aucun appel après expiration", async () => {
  let calls = 0;
  const fetchImpl = (async () => {
    calls++;
    return err(503, "busy", { "Retry-After": "60" });
  }) as typeof fetch;
  const c = new GatewayClient({ baseUrl: "http://gw", apiKey: KEY, fetch: fetchImpl, timeoutMs: 40 });
  await assert.rejects(c.models(), DeadlineExceededError);
  assert.equal(calls, 1);
});

test("attente du travail : le délai interrompt aussi la lecture d'un corps incomplet", async () => {
  let signal: AbortSignal | null | undefined;
  const c = client((_url, init) => {
    signal = init.signal;
    return new Response(new ReadableStream({
      start(controller) { controller.enqueue(new TextEncoder().encode('{"id":"j1",')); },
    }));
  });
  await assert.rejects(c.waitJob("j1", 40, 10), DeadlineExceededError);
  assert.ok(signal?.aborted);
});

test("délai invalide : refus de configurations non finies", () => {
  assert.throws(() => new GatewayClient({ baseUrl: "http://gw", apiKey: KEY, timeoutMs: Infinity }), RangeError);
});

test("refus en navigateur et sans clé", () => {
  assert.throws(() => new GatewayClient({ baseUrl: "http://gw", apiKey: "" }));
  (globalThis as { window?: unknown }).window = {};
  try {
    assert.throws(() => new GatewayClient({ baseUrl: "http://gw", apiKey: KEY }), /navigateur/);
  } finally {
    delete (globalThis as { window?: unknown }).window;
  }
});

test("contrat : chaque opération /v1 de l'OpenAPI est couverte", () => {
  const spec = JSON.parse(readFileSync(new URL("../../../../docs/openapi.json", import.meta.url), "utf-8")) as {
    paths: Record<string, Record<string, unknown>>;
  };
  const ops = Object.entries(spec.paths).filter(([p]) => p.startsWith("/v1/"))
    .flatMap(([p, item]) => Object.keys(item).map((m) => `${m.toUpperCase()} ${p}`)).sort();
  assert.deepEqual(Object.keys(OPERATIONS).sort(), ops);
  for (const name of Object.values(OPERATIONS)) assert.equal(typeof GatewayClient.prototype[name], "function");
});

test("qualité : les requêtes suivent le contrat et le rejeu garde le condensat", async () => {
  const seen: Array<{ url: string; method: string | undefined; body?: string; requestId?: string }> = [];
  const id = "89454148-ed99-4f82-b657-06563623e4ad";
  const digest = "a".repeat(64);
  const submitted = { id, digest };
  let decisions = 0;
  const gateway = client((url, init) => {
    seen.push({ url, method: init.method, body: init.body as string | undefined,
      requestId: (init.headers as Record<string, string>)["X-Request-ID"] });
    if (url.endsWith("/decision")) {
      return ++decisions === 1 ? err(503, "quality_audit_unavailable", { "Retry-After": "0" })
        : ok({ dossier_id: id, digest, decision: "approved" });
    }
    return url.endsWith("/history") ? ok({ dossier: submitted, decisions: [] }) : ok(submitted);
  });
  const body = { reference: "expense-source-a", version: 1, policy_id: "kora-finance.invoice", candidates: [] };
  assert.equal((await gateway.qualitySubmit(body, "quality-submit-01")).id, id);
  assert.equal((await gateway.qualityDossier(id)).digest, digest);
  assert.equal((await gateway.qualityDecide(id, { digest, approve: true }, "quality-review-01")).decision,
    "approved");
  assert.equal((await gateway.qualityHistory(id)).dossier.id, id);
  assert.deepEqual(seen.map((x) => [x.method, x.url]), [
    ["POST", "http://gw/v1/quality/dossiers"], ["GET", `http://gw/v1/quality/dossiers/${id}`],
    ["POST", `http://gw/v1/quality/dossiers/${id}/decision`],
    ["POST", `http://gw/v1/quality/dossiers/${id}/decision`],
    ["GET", `http://gw/v1/quality/dossiers/${id}/history`],
  ]);
  assert.deepEqual(JSON.parse(seen[0]!.body!), body);
  assert.equal(seen[0]!.requestId, "quality-submit-01");
  assert.deepEqual(seen[2], seen[3]);
  assert.deepEqual(JSON.parse(seen[3]!.body!), { digest, approve: true });
  assert.equal(seen[3]!.requestId, "quality-review-01");
});

// Bout en bout contre une passerelle réelle (Ollama simulé) lancée par la CI.
const E2E_URL = process.env.DSIG_E2E_URL;
test("bout en bout contre la passerelle", { skip: !E2E_URL && "DSIG_E2E_URL non défini" }, async () => {
  const c = new GatewayClient({ baseUrl: E2E_URL!, apiKey: process.env.DSIG_E2E_KEY!, maxRetries: 0 });
  const r = await c.chat("Combien font 2+2 ?", { maxTokens: 16, requestId: "sdk-ts-e2e-000001" });
  assert.equal(r.request_id, "sdk-ts-e2e-000001");
  assert.equal(typeof r.text, "string");
  const m = await c.models();
  assert.ok(m.models.length > 0);
  const u = await c.usage();
  assert.equal(u.tenant, "sdk-e2e");
  const j = await c.submitJob("ocr", { document: "d1" }, { idempotencyKey: "sdk-ts-e2e-job-1" });
  assert.equal((await c.submitJob("ocr", { document: "d1" }, { idempotencyKey: "sdk-ts-e2e-job-1" })).id, j.id);
  assert.equal((await c.cancelJob(j.id)).status, "cancelled");
  const org = await c.adminOrganization();
  assert.equal(org.tenant, "sdk-e2e");
  assert.ok(!JSON.stringify(org).includes("sha256"));
  assert.equal((await c.adminConfig()).profile, "ultra-lite");
  assert.ok((await c.adminSecurity()).checks.some((x) => x.id === "no_wildcard_keys" && !x.ok));
  assert.deepEqual((await c.adminJobs()).jobs, []);
  await assert.rejects(c.adminAudit(10), UnavailableError);
  await assert.rejects(new GatewayClient({ baseUrl: E2E_URL!, apiKey: "x".repeat(48) }).models(), AuthenticationError);
});

test("réponse reçue à la limite de l'échéance : rendue, jamais transformée en délai dépassé", async () => {
  // Horloge simulée : la passerelle répond 200 alors que l'échéance (40 ms) vient de
  // passer. Le résultat (traité et facturé) doit être rendu, pas DeadlineExceededError.
  const realNow = performance.now.bind(performance);
  let offset = 0;
  Object.defineProperty(performance, "now", { value: () => realNow() + offset, configurable: true });
  try {
    let calls = 0;
    const fetchImpl = (async () => {
      calls++;
      offset += 1_000;
      return ok({ text: "4", model: "m", request_id: "r1" });
    }) as typeof fetch;
    const c = new GatewayClient({ baseUrl: "http://gw", apiKey: KEY, fetch: fetchImpl, timeoutMs: 40 });
    const r = await c.chat("2+2");
    assert.equal(r.text, "4");
    assert.equal(calls, 1);
  } finally {
    Object.defineProperty(performance, "now", { value: realNow, configurable: true });
  }
});

test("stream: delta fractionné et événement terminal", async () => {
  const c = client((url, init) => {
    assert.equal(url, "http://gw/v1/chat/stream");
    assert.equal((init.headers as Record<string, string>).Authorization, `Bearer ${KEY}`);
    const enc = new TextEncoder();
    return new Response(new ReadableStream({ start(ctrl) {
      ctrl.enqueue(enc.encode('event: delta\ndata: {"te'));
      ctrl.enqueue(enc.encode('xt":"Bonjour"}\n\nevent: done\ndata: {"model":"qwen3:8b"}\n\n'));
      ctrl.close();
    } }), { headers: { "Content-Type": "text/event-stream" } });
  });
  const events = [];
  for await (const event of c.chatStream("Bonjour")) events.push(event);
  assert.deepEqual(events, [{ event: "delta", data: { text: "Bonjour" } },
    { event: "done", data: { model: "qwen3:8b" } }]);
});
