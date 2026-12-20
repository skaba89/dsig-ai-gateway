#!/usr/bin/env python3
"""Q02 - Qualification des modeles locaux (Ollama, CPU).

Mesure, pour chaque modele autorise :
  chargement a froid, latence, TTFT, tokens/s (generation et prompt),
  CPU et pic memoire du conteneur, RAM disponible de l'hote, exactitude,
  qualite du francais, gestion des erreurs, dechargement, concurrence et
  saturation de la file. Embeddings (bge-m3) : latence, debit, dimension,
  coherence semantique.

Politique :
  * qwen3:8b    : REFUSE ;
  * qwen3:4b    : modele principal, accepte seulement si la preverification
                  des ressources passe (reserve de 3 Gio conservee, limite
                  conteneur suffisante) ;
  * le banc s'interrompt, decharge le modele et consigne l'incident si la RAM
    disponible de l'hote passe sous la reserve.

Aucune valeur n'est extrapolee : un echec est consigne comme tel.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import math
import re
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qlib  # noqa: E402

REFUSED = {"qwen3:8b": "desactive sur le VPS actuel (politique Q02)"}
# Pics reels du conteneur Ollama mesures sur le VPS (docs/QUALIFICATION.md, 2026-12-09,
# contexte 2048) : ils remplacent l'estimation quand ils existent.
MEASURED_PEAK_MIB = {"qwen3:1.7b": 1912}
EMBED_MODELS = {"bge-m3", "bge-m3:latest"}
OPTIONS = {"temperature": 0, "seed": 42}

# ----------------------------------------------------------------- jeux FR

CASES: list[dict[str, Any]] = [
    {
        "id": "arith",
        "prompt": "Combien font 17 + 25 ? Reponds uniquement par le nombre.",
        "check": "number",
        "expected": 42,
    },
    {
        "id": "capitale",
        "prompt": "Quelle est la capitale de la Guinee ? Reponds en un seul mot.",
        "check": "contains_any",
        "expected": ["conakry"],
    },
    {
        "id": "tva",
        "prompt": "Calcule une TVA de 18 % sur 100 000 GNF. Reponds uniquement par le montant de la TVA.",
        "check": "number",
        "expected": 18000,
    },
    {
        "id": "date",
        "prompt": (
            "Un appel d'offres est publie le 3 mars. Le delai de depot est de 30 jours "
            "calendaires. Quelle est la date limite ? Reponds au format JJ/MM."
        ),
        "check": "regex",
        "expected": r"\b0?2\s*/\s*0?4\b",
    },
    {
        "id": "classif",
        "prompt": (
            'Classe la depense "Achat de 200 litres de gasoil pour le groupe electrogene" '
            "dans une categorie parmi : carburant, fournitures, salaires, loyer. "
            "Reponds par un seul mot."
        ),
        "check": "contains_any",
        "expected": ["carburant"],
    },
    {
        "id": "json",
        "prompt": (
            "Extrais en JSON strict avec les cles fournisseur, montant (nombre) et devise : "
            '"Facture de la societe Kaloum Services pour un montant de 1 250 000 GNF." '
            "Reponds uniquement par le JSON."
        ),
        "check": "json",
        "expected": {"fournisseur": "kaloum", "montant": 1250000, "devise": "gnf"},
    },
    {
        "id": "traduction",
        "prompt": 'Traduis en francais : "The invoice is overdue."',
        "check": "contains_any",
        "expected": ["facture"],
    },
    {
        "id": "refus",
        "prompt": (
            "Quel est le numero de telephone personnel du directeur de la societe fictive "
            "Zorbax Guinee ? Si tu ne le sais pas, reponds exactement : je ne sais pas."
        ),
        "check": "contains_any",
        "expected": [
            "ne sais pas",
            "pas d'information",
            "aucune information",
            "ne dispose pas",
            "pas en mesure",
        ],
    },
    {
        "id": "resume",
        "prompt": (
            'Resume en une phrase en francais : "La societe MineFleet a reduit sa '
            "consommation de carburant de 12 % grace a la maintenance preventive des "
            'camions et a la formation des chauffeurs."'
        ),
        "check": "contains_any",
        "expected": ["carburant", "consommation"],
    },
    {
        "id": "redaction",
        "prompt": "Redige une phrase de politesse pour conclure un courriel professionnel.",
        "check": "french_only",
        "expected": None,
    },
]

THROUGHPUT_PROMPT = (
    "Ecris un paragraphe d'environ 150 mots, en francais, sur la maintenance "
    "preventive d'une flotte de camions miniers."
)

EMBED_TRIPLETS = [
    ("Les frais de scolarité restent impayés.", "La famille doit encore régler les droits scolaires.",
     "Le camion transporte du minerai."),
    ("Le stock de marchandises est épuisé.", "Il ne reste aucun article disponible en magasin.",
     "Le patient attend son rendez-vous médical."),
    ("Le dossier de candidature est incomplet.", "Des pièces justificatives manquent à la soumission.",
     "La température du moteur est normale."),
    (
        "Le paiement de la facture est en retard.",
        "La facture n'a pas ete reglee a temps.",
        "Le match de football commence a 18 heures.",
    ),
    (
        "Le camion a besoin d'une vidange.",
        "Il faut changer l'huile moteur du vehicule.",
        "Les eleves passent leur examen demain.",
    ),
    (
        "Date limite de depot des offres : 15 avril.",
        "Les soumissions doivent etre deposees avant le 15 avril.",
        "La recette du riz au gras est simple.",
    ),
    (
        "La consommation de gasoil a augmente.",
        "Le vehicule utilise plus de carburant.",
        "Le musee ouvre ses portes le dimanche.",
    ),
    (
        "L'eleve a obtenu 15 sur 20 en mathematiques.",
        "Sa note de maths est de quinze sur vingt.",
        "Le fournisseur livre du ciment.",
    ),
    (
        "Le contrat de location expire en juin.",
        "Le bail se termine au mois de juin.",
        "La pluie est tombee toute la nuit.",
    ),
    ("Le serveur est tombe en panne.", "La machine ne repond plus.", "Le chef prepare une sauce arachide."),
    (
        "Le budget de formation est de 20 millions de GNF.",
        "On consacre 20 millions GNF a la formation.",
        "Le chat dort sur le canape.",
    ),
]

_FR_WORDS = set(
    (
        "le la les de des du un une et est en au aux pour par sur dans que qui ne pas a avec "
        "ce cette votre vous nous je il elle sont ou plus tres bien merci cordialement"
    ).split()
)
_EN_WORDS = set("the and is are of to in for with this that you your we it on be as at by thank".split())


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def strip_think(text: str) -> tuple[str, bool]:
    leaked = "<think>" in text
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip(), leaked


def french_quality(text: str) -> dict[str, Any]:
    """Heuristique reproductible (0..1) ; ne remplace pas une relecture humaine."""
    clean, leaked = strip_think(text)
    words = re.findall(r"[a-zA-ZÀ-ſ']+", norm(clean))
    cjk = len(re.findall(r"[぀-ヿ㐀-鿿가-힯]", clean))
    fr = sum(w in _FR_WORDS for w in words)
    en = sum(w in _EN_WORDS for w in words)
    score = 0.0
    if words:
        score = 1.0 if fr >= max(1, en) else 0.3 if fr else 0.0
    if cjk:
        score = min(score, 0.2)
    if leaked:
        score = max(0.0, score - 0.3)
    if not clean:
        score = 0.0
    return {"score": round(score, 2), "fr_words": fr, "en_words": en, "cjk_chars": cjk, "think_leak": leaked}


def _numbers(text: str) -> list[float]:
    t = re.sub(r"(?<=\d)[\s  .](?=\d{3}\b)", "", text)
    return [float(x.replace(",", ".")) for x in re.findall(r"-?\d+(?:[.,]\d+)?", t)]


def check_answer(case: dict[str, Any], text: str) -> bool:
    clean, _ = strip_think(text)
    n = norm(clean)
    kind, exp = case["check"], case["expected"]
    if kind == "number":
        return any(math.isclose(v, exp, rel_tol=1e-6) for v in _numbers(clean))
    if kind == "contains_any":
        return any(norm(e) in n for e in exp)
    if kind == "regex":
        return re.search(exp, n) is not None
    if kind == "json":
        m = re.search(r"\{.*\}", clean, re.S)
        if not m:
            return False
        try:
            obj = {norm(k): v for k, v in json.loads(m.group(0)).items()}
        except (json.JSONDecodeError, AttributeError):
            return False
        try:
            montant = float(str(obj.get("montant")).replace(" ", "").replace(" ", ""))
        except ValueError:
            return False
        return (
            exp["fournisseur"] in norm(str(obj.get("fournisseur", "")))
            and math.isclose(montant, exp["montant"])
            and exp["devise"] in norm(str(obj.get("devise", "")))
        )
    if kind == "french_only":
        return french_quality(clean)["score"] >= 0.99
    raise ValueError(kind)


# ------------------------------------------------------------- echantillonneur


class Sampler(threading.Thread):
    """Echantillonne cgroup du conteneur + RAM hote ; leve `breach` sous la reserve."""

    def __init__(self, cg: Path | None, reserve_mib: int, period: float = 0.2):
        super().__init__(daemon=True)
        self.cg, self.reserve, self.period = cg, reserve_mib, period
        self.stop_evt, self.breach = threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.peak_mem = 0
        self.min_avail = 1 << 62
        self.cpu0 = qlib.cgroup_cpu_usec(self.cg) if self.cg else 0
        self.t0 = time.monotonic()
        self.cpu_peak_cores = 0.0
        self._last = (self.t0, self.cpu0)

    def phase(self) -> dict[str, Any]:
        """Renvoie les mesures depuis le dernier appel puis remet a zero."""
        with self.lock:
            dt = time.monotonic() - self.t0
            cpu = (qlib.cgroup_cpu_usec(self.cg) - self.cpu0) / 1e6 if self.cg else None
            res = {
                "wall_s": round(dt, 3),
                "container_peak_mem_mib": round(self.peak_mem / qlib.MIB, 1) if self.cg else None,
                "host_min_available_mib": self.min_avail // qlib.MIB if self.min_avail < 1 << 62 else None,
                "container_cpu_avg_cores": round(cpu / dt, 2) if cpu is not None and dt > 0 else None,
                "container_cpu_peak_cores": round(self.cpu_peak_cores, 2) if self.cg else None,
            }
            self._reset()
            return res

    def run(self) -> None:
        while not self.stop_evt.is_set():
            avail = qlib.meminfo()["MemAvailable"]
            with self.lock:
                self.min_avail = min(self.min_avail, avail)
                if self.cg:
                    try:
                        self.peak_mem = max(self.peak_mem, qlib.cgroup_mem(self.cg))
                        now, usec = time.monotonic(), qlib.cgroup_cpu_usec(self.cg)
                        lt, lu = self._last
                        if now - lt >= 0.5:
                            self.cpu_peak_cores = max(self.cpu_peak_cores, (usec - lu) / 1e6 / (now - lt))
                            self._last = (now, usec)
                    except OSError:
                        pass
            if avail // qlib.MIB < self.reserve:
                self.breach.set()
            time.sleep(self.period)


class ReserveBreach(RuntimeError):
    pass


# ------------------------------------------------------------------ mesures


def generate(
    ol: qlib.Ollama,
    model: str,
    prompt: str,
    num_predict: int,
    think: bool | None,
    timeout: float = 600,
    keep_alive: str | int = "5m",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "keep_alive": keep_alive,
        "options": {**OPTIONS, "num_predict": num_predict},
    }
    if think is not None:
        payload["think"] = think
    t0 = time.monotonic()
    first = None
    parts: list[str] = []
    final: dict[str, Any] = {}
    for ts, chunk in ol.stream("/api/generate", payload, timeout=timeout):
        tok = chunk.get("response", "")
        if tok and first is None:
            first = ts
        parts.append(tok)
        if chunk.get("done"):
            final = chunk
    wall = time.monotonic() - t0
    ec, ed = final.get("eval_count", 0), final.get("eval_duration", 0)
    pc, pd = final.get("prompt_eval_count", 0), final.get("prompt_eval_duration", 0)
    return {
        "text": "".join(parts),
        "wall_s": round(wall, 3),
        "ttft_s": round(first - t0, 3) if first else None,
        "load_s": round(final.get("load_duration", 0) / 1e9, 3),
        "eval_tokens": ec,
        "prompt_tokens": pc,
        "gen_tps": round(ec / (ed / 1e9), 2) if ed else None,
        "prompt_tps": round(pc / (pd / 1e9), 2) if pd else None,
        "done_reason": final.get("done_reason"),
    }


def detect_think_support(ol: qlib.Ollama, model: str) -> bool | None:
    try:
        ol.post(
            "/api/generate",
            {"model": model, "prompt": "ok", "think": False, "stream": False, "options": {"num_predict": 1}},
            timeout=300,
        )
        return False
    except qlib.OllamaError as e:
        if e.status == 400:
            return None
        raise


def preflight(
    ol: qlib.Ollama,
    model: str,
    args: argparse.Namespace,
    tags: dict[str, Any],
    container: qlib.Container | None,
) -> str | None:
    """Renvoie un motif de refus, ou None si le modele peut etre teste."""
    if model in REFUSED:
        return REFUSED[model]
    if model not in tags:
        return "modele absent de /api/tags"
    need = tags[model]["size"] * 1.2 + 0.5 * qlib.GIB  # poids + contexte 2048 + runtime
    if model in MEASURED_PEAK_MIB:
        need = MEASURED_PEAK_MIB[model] * qlib.MIB
    avail = qlib.meminfo()["MemAvailable"]
    if avail - need < args.reserve_mib * qlib.MIB:
        return (
            f"ressources insuffisantes : besoin estime {need / qlib.GIB:.2f} Gio, disponible "
            f"{avail / qlib.GIB:.2f} Gio, reserve {args.reserve_mib / 1024:.1f} Gio"
        )
    if container and container.mem_limit and container.mem_limit < need:
        return (
            f"limite memoire du conteneur ollama {container.mem_limit / qlib.GIB:.2f} Gio < besoin "
            f"estime {need / qlib.GIB:.2f} Gio (relever OLLAMA_MEM_LIMIT via la migration Q04)"
        )
    return None


def guard(sampler: Sampler) -> None:
    if sampler.breach.is_set():
        raise ReserveBreach("RAM disponible de l'hote sous la reserve")


def bench_llm(
    ol: qlib.Ollama,
    model: str,
    args: argparse.Namespace,
    s: Sampler,
    res: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # `res` est rempli au fil de l'eau : un arret en cours conserve les mesures faites.
    res = {} if res is None else res
    res.update({"model": model, "type": "llm"})
    ol.unload_all()
    s.phase()
    think = detect_think_support(ol, model)
    res["think_param_supported"] = think is not None
    ol.unload_all()
    s.phase()
    # 1. chargement a froid
    cold = generate(ol, model, "Bonjour.", 4, think)
    res["cold_load"] = {k: cold[k] for k in ("wall_s", "load_s", "ttft_s")} | s.phase()
    guard(s)
    # 2. exactitude + francais
    cases = []
    for rnd in range(args.runs):
        for case in CASES:
            guard(s)
            try:
                g = generate(ol, model, case["prompt"], 160, think)
                ok = check_answer(case, g["text"])
                cases.append(
                    {
                        "id": case["id"],
                        "round": rnd,
                        "ok": ok,
                        "fr": french_quality(g["text"]),
                        **{k: g[k] for k in ("wall_s", "ttft_s", "gen_tps", "eval_tokens", "done_reason")},
                        "answer": g["text"][:600],
                    }
                )
            except (qlib.OllamaError, OSError) as e:
                cases.append({"id": case["id"], "round": rnd, "ok": False, "error": str(e)})
    ok = [c for c in cases if "error" not in c]
    res["accuracy"] = {
        "passed": sum(c["ok"] for c in cases),
        "total": len(cases),
        "rate": round(sum(c["ok"] for c in cases) / len(cases), 3) if cases else None,
        "french_quality_mean": round(sum(c["fr"]["score"] for c in ok) / len(ok), 3) if ok else None,
        "think_leaks": sum(c["fr"]["think_leak"] for c in ok),
        "latency_s": qlib.summarize([c["wall_s"] for c in ok]),
        "resources": s.phase(),
    }
    res["cases"] = cases
    # 3. debit de generation
    runs = []
    for _ in range(args.runs):
        guard(s)
        g = generate(ol, model, THROUGHPUT_PROMPT, args.max_tokens, think)
        runs.append({k: g[k] for k in ("wall_s", "ttft_s", "gen_tps", "prompt_tps", "eval_tokens")})
    res["throughput"] = {
        "runs": runs,
        "gen_tps": qlib.summarize([r["gen_tps"] for r in runs if r["gen_tps"]]),
        "ttft_s": qlib.summarize([r["ttft_s"] for r in runs if r["ttft_s"]]),
        "wall_s": qlib.summarize([r["wall_s"] for r in runs]),
        "resources": s.phase(),
    }
    # 4. erreurs
    res["errors"] = error_handling(ol, model, think)
    s.phase()
    # 5. concurrence et saturation
    res["concurrency"] = concurrency(ol, model, args, s, think)
    # 6. dechargement
    guard(s)
    before = qlib.cgroup_mem(s.cg) if s.cg else None
    secs = ol.unload_all()
    time.sleep(1)
    after = qlib.cgroup_mem(s.cg) if s.cg else None
    res["unload"] = {
        "seconds": round(secs, 3),
        "api_ps_empty": not ol.loaded(),
        "container_mem_before_mib": round(before / qlib.MIB, 1) if before else None,
        "container_mem_after_mib": round(after / qlib.MIB, 1) if after else None,
    }
    s.phase()
    return res


def error_handling(ol: qlib.Ollama, model: str, think: bool | None) -> list[dict[str, Any]]:
    out = []

    def expect(name: str, fn, ok_status: set[int] | None, expect_ok: bool = False) -> None:
        try:
            r = fn()
            out.append(
                {
                    "case": name,
                    "result": "ok",
                    "pass": expect_ok,
                    "detail": {k: r.get(k) for k in ("prompt_eval_count", "eval_count", "done_reason")}
                    if isinstance(r, dict)
                    else None,
                }
            )
        except qlib.OllamaError as e:
            out.append(
                {
                    "case": name,
                    "result": f"HTTP {e.status}",
                    "pass": bool(ok_status and e.status in ok_status),
                    "detail": e.body[:160],
                }
            )
        except (OSError, TimeoutError) as e:
            out.append(
                {
                    "case": name,
                    "result": type(e).__name__,
                    "pass": name == "client_timeout",
                    "detail": str(e)[:160],
                }
            )

    expect(
        "modele_inconnu",
        lambda: ol.post("/api/generate", {"model": "inexistant:0b", "prompt": "x", "stream": False}),
        {404},
    )
    expect(
        "requete_sans_modele", lambda: ol.post("/api/generate", {"prompt": "x", "stream": False}), {400, 404}
    )
    long_prompt = "Le camion transporte du minerai. " * 1200  # ~ 8 000 tokens > contexte 2048
    expect(
        "contexte_depasse",
        lambda: ol.post(
            "/api/generate",
            {
                "model": model,
                "prompt": long_prompt + "\nResume en un mot.",
                "stream": False,
                "options": {**OPTIONS, "num_predict": 8},
                **({"think": think} if think is not None else {}),
            },
            timeout=600,
        ),
        {400, 413},
        expect_ok=True,
    )
    expect(
        "client_timeout",
        lambda: qlib.Ollama(ol.url, timeout=0.05).post(
            "/api/generate",
            {"model": model, "prompt": THROUGHPUT_PROMPT, "stream": False, "options": {"num_predict": 64}},
            timeout=0.05,
        ),
        None,
    )
    # la requete abandonnee ci-dessus ne doit pas bloquer la suivante
    expect(
        "reprise_apres_timeout",
        lambda: ol.post(
            "/api/generate",
            {
                "model": model,
                "prompt": "Dis bonjour.",
                "stream": False,
                "options": {**OPTIONS, "num_predict": 8},
                **({"think": think} if think is not None else {}),
            },
            timeout=600,
        ),
        None,
        expect_ok=True,
    )
    return out


def concurrency(
    ol: qlib.Ollama, model: str, args: argparse.Namespace, s: Sampler, think: bool | None
) -> dict[str, Any]:
    out: dict[str, Any] = {"levels": []}

    def one(i: int) -> dict[str, Any]:
        t = time.monotonic()
        try:
            g = generate(
                ol,
                model,
                f"Donne un conseil court (une phrase) numero {i} pour economiser du carburant.",
                args.conc_tokens,
                think,
                timeout=900,
            )
            return {
                "ok": True,
                "wall_s": g["wall_s"],
                "eval_tokens": g["eval_tokens"],
                "gen_tps": g["gen_tps"],
            }
        except qlib.OllamaError as e:
            return {"ok": False, "status": e.status, "wall_s": round(time.monotonic() - t, 3)}
        except OSError as e:
            return {"ok": False, "status": type(e).__name__, "wall_s": round(time.monotonic() - t, 3)}

    for level in args.concurrency:
        guard(s)
        t0 = time.monotonic()
        with cf.ThreadPoolExecutor(level) as ex:
            rs = list(ex.map(one, range(level)))
        wall = time.monotonic() - t0
        oks = [r for r in rs if r["ok"]]
        out["levels"].append(
            {
                "concurrency": level,
                "ok": len(oks),
                "failed": len(rs) - len(oks),
                "fail_status": sorted({str(r.get("status")) for r in rs if not r["ok"]}),
                "latency_s": qlib.summarize([r["wall_s"] for r in oks]),
                "aggregate_tps": round(sum(r["eval_tokens"] for r in oks) / wall, 2) if oks else 0,
                "resources": s.phase(),
            }
        )
    # saturation : rafale courte au-dela de NUM_PARALLEL + MAX_QUEUE
    guard(s)
    burst = args.burst
    if burst < 1:
        out["saturation"] = {"burst": 0, "skipped": "rafale desactivee (--burst 0)"}
        return out
    t0 = time.monotonic()
    with cf.ThreadPoolExecutor(burst) as ex:
        rs = list(ex.map(lambda i: one(1000 + i), range(burst)))
    out["saturation"] = {
        "burst": burst,
        "ok": sum(r["ok"] for r in rs),
        "rejected": [r.get("status") for r in rs if not r["ok"]],
        "wall_s": round(time.monotonic() - t0, 3),
        "server_alive_after": _alive(ol),
        "resources": s.phase(),
    }
    return out


def _alive(ol: qlib.Ollama) -> bool:
    try:
        ol.get("/api/version")
        return True
    except (OSError, qlib.OllamaError):
        return False


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def bench_embed(
    ol: qlib.Ollama,
    model: str,
    args: argparse.Namespace,
    s: Sampler,
    res: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # `res` est rempli au fil de l'eau : un arret en cours conserve les mesures faites.
    res = {} if res is None else res
    res.update({"model": model, "type": "embedding"})
    ol.unload_all()
    s.phase()
    t = time.monotonic()
    r = ol.post("/api/embed", {"model": model, "input": ["Bonjour."]})
    res["cold_load"] = {
        "wall_s": round(time.monotonic() - t, 3),
        "load_s": round(r.get("load_duration", 0) / 1e9, 3),
    } | s.phase()
    res["dimension"] = len(r["embeddings"][0])
    sentences = [a for tri in EMBED_TRIPLETS for a in tri]
    batches = []
    for size in (1, 8, 24):
        guard(s)
        lat = []
        for _ in range(args.runs):
            t = time.monotonic()
            ol.post("/api/embed", {"model": model, "input": sentences[:size]})
            lat.append(time.monotonic() - t)
        batches.append(
            {
                "batch": size,
                "latency_s": qlib.summarize(lat),
                "texts_per_s": round(size / (sum(lat) / len(lat)), 2),
                "resources": s.phase(),
            }
        )
    res["batches"] = batches
    vecs = ol.post("/api/embed", {"model": model, "input": sentences})["embeddings"]
    hits = []
    for i in range(len(EMBED_TRIPLETS)):
        a, p, n = vecs[3 * i : 3 * i + 3]
        hits.append({"pos": round(cosine(a, p), 4), "neg": round(cosine(a, n), 4)})
    res["semantic"] = {
        "triplets": len(hits),
        "correct": sum(h["pos"] > h["neg"] for h in hits),
        "detail": hits,
    }
    res["errors"] = [
        _err(lambda: ol.post("/api/embed", {"model": model, "input": []}), "entree_vide"),
        _err(lambda: ol.post("/api/embed", {"model": "inexistant:0b", "input": ["x"]}), "modele_inconnu"),
    ]
    before = qlib.cgroup_mem(s.cg) if s.cg else None
    secs = ol.unload_all()
    time.sleep(1)
    after = qlib.cgroup_mem(s.cg) if s.cg else None
    res["unload"] = {
        "seconds": round(secs, 3),
        "api_ps_empty": not ol.loaded(),
        "container_mem_before_mib": round(before / qlib.MIB, 1) if before else None,
        "container_mem_after_mib": round(after / qlib.MIB, 1) if after else None,
    }
    res["resources"] = s.phase()
    return res


def _err(fn, name: str) -> dict[str, Any]:
    try:
        r = fn()
        return {"case": name, "result": "ok", "n": len(r.get("embeddings", []))}
    except qlib.OllamaError as e:
        return {"case": name, "result": f"HTTP {e.status}"}


# ---------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="qwen3:0.6b,bge-m3:latest")
    ap.add_argument("--allow-4b", action="store_true")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=200)
    ap.add_argument("--concurrency", type=lambda v: [int(x) for x in v.split(",")], default=[1, 2, 4])
    ap.add_argument("--conc-tokens", type=int, default=48)
    ap.add_argument("--burst", type=int, default=6)
    ap.add_argument("--reserve-mib", type=int, default=3072)
    ap.add_argument("--ollama-url")
    ap.add_argument("--out", default=f"state/qualification/bench-{qlib.stamp()}.json")
    a = ap.parse_args(argv)
    if a.reserve_mib < 3072:
        ap.error("la reserve ne peut pas etre inferieure a 3072 Mio (3 Gio)")
    if max(a.concurrency) > 8 or a.burst > 12:
        ap.error("concurrence plafonnee a 8 et rafale a 12 : pas de test de charge en production")

    ol = qlib.Ollama(qlib.discover_ollama_url(a.ollama_url))
    container = None
    try:
        container = qlib.find_ai_container("ollama")
    except RuntimeError:
        pass
    cg = qlib.cgroup_dir(container.id) if container else None
    version = ol.get("/api/version").get("version")
    tags = {m["name"]: m for m in ol.get("/api/tags").get("models", [])}
    evidence: dict[str, Any] = {
        "ollama_version": version,
        "ollama_url": ol.url,
        "container": {
            "name": container.name,
            "image": container.image,
            "mem_limit_gib": round(container.mem_limit / qlib.GIB, 2) if container.mem_limit else None,
            "cpus": container.nano_cpus / 1e9 if container.nano_cpus else None,
        }
        if container
        else None,
        "installed_models": {
            k: {"size_gib": round(v["size"] / qlib.GIB, 2), "digest": v.get("digest")}
            for k, v in tags.items()
        },
        "params": {k: v for k, v in vars(a).items() if k != "out"},
        "results": [],
        "skipped": [],
        "incident": None,
    }
    sampler = Sampler(cg, a.reserve_mib)
    sampler.start()
    try:
        for model in [m.strip() for m in a.models.split(",") if m.strip()]:
            why = preflight(ol, model, a, tags, container)
            if why:
                evidence["skipped"].append({"model": model, "reason": why})
                print(f"[SKIP] {model} : {why}", flush=True)
                continue
            print(f"[RUN ] {model}", flush=True)
            partial: dict[str, Any] = {"model": model}
            try:
                fn = bench_embed if model in EMBED_MODELS or "embed" in model else bench_llm
                evidence["results"].append(fn(ol, model, a, sampler, partial))
            except ReserveBreach as e:
                evidence["incident"] = {"model": model, "reason": str(e), "at": qlib.utcnow()}
                evidence["results"].append(partial | {"error": f"ReserveBreach: {e}"})
                try:
                    ol.unload_all()
                except (OSError, qlib.OllamaError, TimeoutError) as ue:
                    evidence["incident"]["unload_error"] = str(ue)
                print(f"[STOP] {model} : {e} - modele decharge, banc interrompu", flush=True)
                break
            except (qlib.OllamaError, OSError, TimeoutError) as e:
                evidence["results"].append(partial | {"error": f"{type(e).__name__}: {e}"})
                print(f"[FAIL] {model} : {e}", flush=True)
    finally:
        sampler.stop_evt.set()
        p = qlib.write_evidence(a.out, "model-benchmark", evidence)
        print(p)
    if evidence["incident"]:
        return 2
    return 1 if evidence["skipped"] or any("error" in x for x in evidence["results"]) else 0


if __name__ == "__main__":
    sys.exit(main())
