/**
 * Cockpit bout en bout : navigateur réel -> BFF réel -> passerelle réelle (Ollama simulé).
 * Captures d'écran écrites dans e2e/screenshots/ (artefact CI).
 */
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

const TOKEN = readFileSync(process.env.COCKPIT_TOKEN_FILE!, "utf-8").trim();
const KEY = readFileSync(process.env.GATEWAY_KEY_FILE!, "utf-8").trim();
const SCREENS = ["cockpit", "modeles", "applications", "organisations", "quotas", "playground", "documents",
  "travaux", "infrastructure", "securite", "audit", "sauvegardes", "configuration"];
const UNAVAILABLE = new Set(["organisations", "documents", "securite", "audit", "configuration"]);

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
  await page.screenshot({ path: "e2e/screenshots/00-acces-refuse.png", fullPage: true });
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
    await page.screenshot({ path: `e2e/screenshots/${String(i + 1).padStart(2, "0")}-${id}.png`, fullPage: true });
  }
  await page.goto("/#modeles");
  await expect(page.getByRole("cell", { name: "qwen3:0.6b" })).toBeVisible();
  await page.goto("/#applications");
  await expect(page.getByRole("cell", { name: "suspended" })).toBeVisible();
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
  await page.screenshot({ path: "e2e/screenshots/14-playground-reponse.png", fullPage: true });
});
