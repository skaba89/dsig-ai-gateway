/**
 * Cockpit bout en bout : navigateur réel -> BFF réel -> passerelle réelle (Ollama simulé).
 * Captures d'écran écrites dans e2e/screenshots/ (artefact CI).
 * COCKPIT_PROFILE=enterprise (V22) : passerelle avec PostgreSQL et Valkey réels ;
 * documents, travaux et audit sont alors créés par de vrais appels puis relus.
 */
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

const TOKEN = readFileSync(process.env.COCKPIT_TOKEN_FILE!, "utf-8").trim();
const KEY = readFileSync(process.env.GATEWAY_KEY_FILE!, "utf-8").trim();
const SCREENS = ["cockpit", "modeles", "applications", "organisations", "quotas", "playground", "documents",
  "travaux", "infrastructure", "securite", "audit", "sauvegardes", "configuration"];
const ENTERPRISE = process.env.COCKPIT_PROFILE === "enterprise";
const SHOTS = ENTERPRISE ? "e2e/screenshots/enterprise" : "e2e/screenshots";
// Ultra-Lite (sans PostgreSQL) : documents et audit sont absents, pas en erreur.
const UNAVAILABLE = new Set(ENTERPRISE ? [] : ["documents", "audit"]);

const AXE = readFileSync("node_modules/axe-core/axe.min.js", "utf-8");

/** Règles WCAG 2.2 A et AA vérifiables automatiquement ; ne remplace pas un essai au lecteur d'écran. */
async function accessible(page: Page, screen: string) {
  await page.evaluate(AXE);
  const problems = await page.evaluate(async () => {
    const run = (globalThis as any).axe.run;
    const { violations, passes } = await run(document, {
      runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] });
    if (!passes.length) return ["aucune règle exécutée"];
    return violations.map((v: any) => `${v.id} : ${v.nodes.map((n: any) => n.target.join(" ")).join(", ")}`);
  });
  expect.soft(problems, `accessibilité : ${screen}`).toEqual([]);
}

async function login(page: Page) {
  await page.goto("/");
  await page.getByLabel("Jeton opérateur").fill(TOKEN);
  await page.getByRole("button", { name: "Se connecter" }).click();
  await expect(page.getByRole("navigation")).toBeVisible();
}

test("accès refusé sans jeton valide, et API fermée sans session", async ({ page, request }) => {
  expect((await request.get("/api/models")).status()).toBe(401);
  await page.goto("/");
  await page.getByLabel("Jeton opérateur").fill("mauvais-jeton-mauvais-jeton-0000");
  await page.getByRole("button", { name: "Se connecter" }).click();
  await expect(page.getByRole("alert")).toHaveText("Jeton refusé.");
  await accessible(page, "connexion");
  await page.screenshot({ path: `${SHOTS}/00-acces-refuse.png`, fullPage: true });
});

test("les 13 écrans : données réelles ou état « indisponible » explicite, jamais la clé", async ({ page }) => {
  const bodies: string[] = [];
  page.on("response", async (r) => { try { bodies.push(await r.text()); } catch { /* binaire */ } });
  await login(page);
  for (const [i, id] of SCREENS.entries()) {
    await page.goto(`/#${id}`);
    await expect(page.locator('[data-state="loading"]')).toHaveCount(0);
    if (UNAVAILABLE.has(id)) {
      await expect(page.locator('[data-state="unavailable"]').first()).toContainText("Indisponible");
    } else {
      await expect(page.locator('[data-state="error"]')).toHaveCount(0);
    }
    await accessible(page, id);
    await page.screenshot({ path: `${SHOTS}/${String(i + 1).padStart(2, "0")}-${id}.png`, fullPage: true });
  }
  await page.goto("/#modeles");
  await expect(page.getByRole("cell", { name: "qwen3:0.6b" })).toBeVisible();
  await page.goto("/#applications");
  await expect(page.getByRole("cell", { name: "suspended" })).toBeVisible();
  // V21 : écrans d'administration alimentés par la passerelle (tenant de la clé du cockpit).
  await page.goto("/#organisations");
  await expect(page.locator(".kpi").filter({ hasText: "Tenant" })).toContainText("sdk-e2e");
  await expect(page.getByRole("cell", { name: "c-e2e" })).toBeVisible();
  await page.goto("/#securite");
  await expect(page.getByRole("row").filter({ hasText: "no_wildcard_keys" })).toContainText("à traiter");
  await page.goto("/#configuration");
  await expect(page.getByRole("row").filter({ hasText: "profile" })).toContainText(ENTERPRISE ? "enterprise" : "ultra-lite");
  if (!ENTERPRISE) {
    await page.goto("/#travaux");
    await expect(page.locator('[data-state="empty"]')).toContainText("Aucun travail");
    await page.goto("/#audit");
    await expect(page.locator('[data-state="unavailable"]')).toContainText("profil Enterprise");
  }
  // La clé de la passerelle n'apparaît dans aucune réponse ni dans le stockage du navigateur.
  expect(bodies.some((b) => b.includes(KEY))).toBe(false);
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }) + document.cookie);
  expect(storage.includes(KEY)).toBe(false);
  expect(storage).not.toContain("dsig_cockpit"); // cookie HttpOnly : illisible en JavaScript
});

test("playground : appel réel via le BFF", async ({ page }) => {
  await login(page);
  await page.goto("/#playground");
  await page.getByLabel("Invite").fill("Combien font 2+2 ?");
  await page.getByRole("button", { name: "Envoyer" }).click();
  await expect(page.getByTestId("answer")).toHaveText("4");   // réponse fixe de l'Ollama simulé
  await page.screenshot({ path: `${SHOTS}/14-playground-reponse.png`, fullPage: true });

  await page.getByRole("link", { name: "Cockpit", exact: true }).click();
  const latencies = page.getByRole("region", { name: "Latences depuis le démarrage" });
  const inference = latencies.getByRole("row").filter({ hasText: "Inférences de chat" });
  await expect(inference.getByRole("cell").nth(1)).toHaveText(/^[1-9]\d*$/);
  await expect(inference.getByRole("cell").nth(4)).toHaveText(/^[≤>] \d/);
  const overview = page.waitForResponse((response) => response.url().endsWith("/api/overview"));
  await page.getByRole("button", { name: "Actualiser" }).click();
  expect((await overview).ok()).toBe(true);
  await expect(page.locator(".kpi").filter({ hasText: "Tokens de réponse" }).locator("strong")).toHaveText(/^[1-9]\d*$/);
  await page.screenshot({ path: `${SHOTS}/15-cockpit-latences.png`, fullPage: true });

  for (const width of [768, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.reload();
    await expect(latencies).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    await accessible(page, `cockpit ${width}px`);
    await page.screenshot({ path: `${SHOTS}/16-cockpit-${width}px.png`, fullPage: true });
  }
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Aller au contenu" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  const modelsLink = page.getByRole("link", { name: "Modèles" });
  await modelsLink.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Modèles", level: 1 })).toBeFocused();
  const models = page.getByRole("region", { name: "Tableau — Modèle" });
  await expect(models.getByRole("cell", { name: "qwen3:0.6b" })).toBeVisible();
  expect(await models.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeGreaterThan(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await models.focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => models.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  await page.screenshot({ path: `${SHOTS}/17-modeles-mobile.png`, fullPage: true });
});

test("profil Enterprise : document, travail et audit réels relus par le cockpit", async ({ page, request }) => {
  test.skip(!ENTERPRISE, "passerelle Ultra-Lite");
  const gw = process.env.GATEWAY_URL!;
  const auth = { Authorization: `Bearer ${KEY}` };
  // Appels directs à la passerelle (comme une application DSIG), jamais depuis le navigateur.
  const up = await request.post(`${gw}/v1/rag/documents`, { headers: { ...auth, "X-Request-ID": "cockpit-e2e-ingest-01" },
    multipart: { file: { name: "dao-2027-014.txt", mimeType: "text/plain",
      buffer: Buffer.from("Date limite de dépôt des offres : 15 mars 2027 à 10 heures.") }, collection: "dao-2027" } });
  expect(up.status()).toBe(200);
  const doc = (await up.json()).document_id as string;
  const job = await request.post(`${gw}/v1/jobs`, { headers: auth,
    data: { type: "ocr", payload: { document: doc }, idempotency_key: "cockpit-e2e-job-0001" } });
  expect(job.status()).toBe(202);
  const jobId = (await job.json()).id as string;

  await login(page);
  await page.goto("/#documents");
  const row = page.getByRole("row").filter({ hasText: "dao-2027-014.txt" });
  await expect(row).toContainText("dao-2027");
  await expect(row).toContainText("ready");
  await page.screenshot({ path: `${SHOTS}/20-documents-reels.png`, fullPage: true });
  await page.goto("/#travaux");
  await expect(page.getByRole("cell", { name: jobId })).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/21-travaux-reels.png`, fullPage: true });
  await page.goto("/#audit");
  const entry = page.getByRole("row").filter({ hasText: "cockpit-e2e-ingest-01" });
  await expect(entry).toContainText("document.ingest");
  await expect(entry).toContainText("c-e2e");
  await page.screenshot({ path: `${SHOTS}/22-audit-reel.png`, fullPage: true });
  await page.goto("/#quotas");
  // Compteurs décomptés dans Valkey réel : 1 document ce mois, 1 travail aujourd'hui.
  await expect(page.getByRole("row").filter({ hasText: "documents_per_month" }).getByRole("cell").nth(2)).toHaveText("1");
  await expect(page.getByRole("row").filter({ hasText: "jobs_per_day" }).getByRole("cell").nth(2)).toHaveText("1");
});
