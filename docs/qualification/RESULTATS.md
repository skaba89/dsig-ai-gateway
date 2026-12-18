# Resultats de qualification independante (genere)

Genere par `scripts/qualification/report.py` a partir des fichiers de preuve cites. Ne pas editer a la main.

## Banc des modeles - run-20261212T070601Z

Source : `docs/qualification/evidence/run-20261212T070601Z/bench.json` (2026-12-12T07:09:19Z, Ollama 0.40.21)
Conteneur : {'name': 'dsig-ai-gateway-ollama-1', 'image': 'ollama/ollama:0.40.21', 'mem_limit_gib': 2.0, 'cpus': 2.0}

- **qwen3:1.7b** non teste : limite memoire du conteneur ollama 2.00 Gio < besoin estime 2.02 Gio (relever OLLAMA_MEM_LIMIT via la migration Q04)

| Modele | Chargement a froid (s) | Exactitude | FR | tok/s p50 | TTFT p50 (s) | Pic memoire conteneur (Mio) | RAM hote min (Mio) | Dechargement (s) |
|---|---|---|---|---|---|---|---|---|
| qwen3:0.6b | ERREUR : URLError: <urlopen error [Errno 111] Connection refused> ||||||||
| bge-m3:latest | ERREUR : URLError: <urlopen error [Errno 111] Connection refused> ||||||||
## Banc des modeles - run-20261212T220145Z

Source : `docs/qualification/evidence/run-20261212T220145Z/bench.json` (2026-12-12T22:27:02Z, Ollama 0.40.21)
Conteneur : {'name': 'dsig-ai-gateway-ollama-1', 'image': 'ollama/ollama:0.40.21', 'mem_limit_gib': 2.0, 'cpus': 2.0}

- **bge-m3:latest** non teste : ressources insuffisantes : besoin estime 1.79 Gio, disponible 3.67 Gio, reserve 3.0 Gio

| Modele | Chargement a froid (s) | Exactitude | FR | tok/s p50 | TTFT p50 (s) | Pic memoire conteneur (Mio) | RAM hote min (Mio) | Dechargement (s) |
|---|---|---|---|---|---|---|---|---|
| qwen3:0.6b | 7.004 | 21/30 | 0.7 | 4.84 | 0.383 | 1931.7 | 4677 | 0.139 |
| qwen3:1.7b | ERREUR : URLError: <urlopen error [Errno 111] Connection refused> ||||||||

### Concurrence et saturation - qwen3:0.6b

| Concurrence | OK | Echecs | Latence p50 (s) | p95 (s) | Debit agrege (tok/s) |
|---|---|---|---|---|---|
| 1 | 1 | 0  | 2.91 | 2.91 | 4.11 |
| 2 | 2 | 0  | 9.034 | 14.744 | 2.67 |
| 4 | 4 | 0  | 11.84 | 15.966 | 5.31 |

Rafale de 6 : 6 OK, rejets [], serveur vivant apres : True.

Gestion des erreurs : modele_inconnu=HTTP 404, requete_sans_modele=HTTP 404, contexte_depasse=ok, client_timeout=TimeoutError, reprise_apres_timeout=ok
## Banc des modeles - run-20261212T223223Z

Source : `docs/qualification/evidence/run-20261212T223223Z/bench.json` (2026-12-12T22:47:27Z, Ollama 0.40.21)
Conteneur : {'name': 'dsig-ai-gateway-ollama-1', 'image': 'ollama/ollama:0.40.21', 'mem_limit_gib': 2.0, 'cpus': 2.0}


| Modele | Chargement a froid (s) | Exactitude | FR | tok/s p50 | TTFT p50 (s) | Pic memoire conteneur (Mio) | RAM hote min (Mio) | Dechargement (s) |
|---|---|---|---|---|---|---|---|---|
| qwen3:1.7b | 10.12 | 21/30 | 0.5 | 2.4 | 1.378 | 2048.0 | 3792 | 0.224 |

### Concurrence et saturation - qwen3:1.7b

| Concurrence | OK | Echecs | Latence p50 (s) | p95 (s) | Debit agrege (tok/s) |
|---|---|---|---|---|---|
| 1 | 1 | 0  | 13.397 | 13.397 | 0.97 |
| 2 | 2 | 0  | 7.395 | 10.454 | 2.59 |

rafale desactivee (--burst 0).

Gestion des erreurs : modele_inconnu=HTTP 404, requete_sans_modele=HTTP 404, contexte_depasse=ok, client_timeout=TimeoutError, reprise_apres_timeout=ok
## Banc des modeles - run-20261212T230920Z

Source : `docs/qualification/evidence/run-20261212T230920Z/bench.json` (2026-12-12T23:12:56Z, Ollama 0.40.21)
Conteneur : {'name': 'dsig-ai-gateway-ollama-1', 'image': 'ollama/ollama:0.40.21', 'mem_limit_gib': 2.0, 'cpus': 2.0}


| Modele | Chargement a froid (s) | Exactitude | FR | tok/s p50 | TTFT p50 (s) | Pic memoire conteneur (Mio) | RAM hote min (Mio) | Dechargement (s) |
|---|---|---|---|---|---|---|---|---|
| bge-m3:latest | 6.164 | semantique 8/8 | - | - | - | 1937.7 | 4510 | 0.159 |

## Non-regression des applications - run-20261212T070601Z

Source : `docs/qualification/evidence/run-20261212T070601Z/nonreg-verdict.json`

- PASS **kora-finance**
- PASS **kora-demo**
- PASS **gestion-scolaire-pro**
- PASS **minefleet-360**
- FAIL **coderoute-guinee** : <url> p95 0.163s->0.338s
- FAIL **geovision** : <url> p95 0.181s->0.486s
- PASS **dsig-consulting**
- PASS **proxy-caddy**

## Non-regression des applications - run-20261212T220145Z

Source : `docs/qualification/evidence/run-20261212T220145Z/nonreg-verdict.json`

- PASS **kora-finance**
- PASS **kora-demo**
- PASS **gestion-scolaire-pro**
- PASS **minefleet-360**
- FAIL **coderoute-guinee** : <url> p95 0.312s->0.863s
- PASS **geovision**
- PASS **dsig-consulting**
- PASS **proxy-caddy**

## Non-regression des applications - run-20261212T223223Z

Source : `docs/qualification/evidence/run-20261212T223223Z/nonreg-verdict.json`

- PASS **kora-finance**
- PASS **kora-demo**
- PASS **gestion-scolaire-pro**
- PASS **minefleet-360**
- PASS **coderoute-guinee**
- PASS **geovision**
- PASS **dsig-consulting**
- PASS **proxy-caddy**

## Non-regression des applications - run-20261212T230920Z

Source : `docs/qualification/evidence/run-20261212T230920Z/nonreg-verdict.json`

- PASS **kora-finance**
- PASS **kora-demo**
- PASS **gestion-scolaire-pro**
- PASS **minefleet-360**
- PASS **coderoute-guinee**
- PASS **geovision**
- PASS **dsig-consulting**
- PASS **proxy-caddy**

## Qualification metier (donnees synthetiques)

### invoices (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "error": "OllamaError: HTTP 500: {\"error\":\"an error was encountered while running the model: unexpected EOF\"}"
}
```

### tenders (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "error": "RemoteDisconnected: Remote end closed connection without response"
}
```

### rag (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "error": "URLError: <urlopen error [Errno 111] Connection refused>"
}
```

### expenses (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "error": "URLError: <urlopen error [Errno 111] Connection refused>"
}
```

### forecast (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "engine": "naif saisonnier seul (dsig_ml non installe)",
 "series": [
  {
   "id": "serie-0",
   "naive_mae": 11.818,
   "naive_mape": 0.075
  },
  {
   "id": "serie-1",
   "naive_mae": 16.828,
   "naive_mape": 0.0365
  },
  {
   "id": "serie-2",
   "naive_mae": 2.207,
   "naive_mape": 0.0334
  }
 ]
}
```

### anomalies (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "engine": "z-score robuste (dsig_ml non installe)",
 "series": [
  {
   "id": "camion-0",
   "expected": 6,
   "robust_z": {
    "precision": 1.0,
    "recall": 0.8333,
    "f1": 0.9091
   }
  },
  {
   "id": "camion-1",
   "expected": 6,
   "robust_z": {
    "precision": 1.0,
    "recall": 1.0,
    "f1": 1.0
   }
  }
 ]
}
```

### french (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "error": "URLError: <urlopen error [Errno 111] Connection refused>"
}
```

### ocr (`business-20261212T224735Z.json`, LLM qwen3:1.7b)

```json
{
 "skipped": "OCR via passerelle Enterprise : --gateway-url et --gateway-key-env requis"
}
```

### Echecs d'execution

- `business-20261212T224735Z.json` (LLM qwen3:1.7b) : invoices - OllamaError: HTTP 500: {"error":"an error was encountered while running the model: unexpected EOF"}
- `business-20261212T224735Z.json` (LLM qwen3:1.7b) : tenders - RemoteDisconnected: Remote end closed connection without response
- `business-20261212T224735Z.json` (LLM qwen3:1.7b) : rag - URLError: <urlopen error [Errno 111] Connection refused>
- `business-20261212T224735Z.json` (LLM qwen3:1.7b) : expenses - URLError: <urlopen error [Errno 111] Connection refused>
- `business-20261212T224735Z.json` (LLM qwen3:1.7b) : french - URLError: <urlopen error [Errno 111] Connection refused>

## GO / NO-GO - activation IA sur le VPS (profil Ultra-Lite)

| Critere | Statut | Detail | Preuve |
|---|---|---|---|
| Qwen3 0.6B : exactitude | **PASS** | 70% (seuil 60%) | `run-20261212T220145Z/bench.json` |
| Qwen3 0.6B : debit generation | **FAIL** | p50 4.84 tok/s (seuil 5.0) | `run-20261212T220145Z/bench.json` |
| Qwen3 0.6B : latence p95 des cas | **PASS** | 13.005 s (seuil 30.0 s) | `run-20261212T220145Z/bench.json` |
| Qwen3 1.7B : exactitude | **PASS** | 70% (seuil 60%) | `run-20261212T223223Z/bench.json` |
| Qwen3 1.7B : debit generation | **FAIL** | p50 2.4 tok/s (seuil 5.0) | `run-20261212T223223Z/bench.json` |
| Qwen3 1.7B : latence p95 des cas | **FAIL** | 60.638 s (seuil 30.0 s) | `run-20261212T223223Z/bench.json` |
| BGE-M3 : coherence semantique | **PASS** | 8/8 triplets | `run-20261212T230920Z/bench.json` |
| Reserve 3 Gio preservee (garde-fou) | **PASS** | incidents=aucun ; RAM min relevee=3458 Mio | `run-20261212T230920Z/bench.json` |
| Stabilite : aucun arret par le garde-fou | **FAIL** | 3 arret(s) : CPU hote 98.2%; PSI memory full avg10=6.56; oom_kill 6 -> 7 | `run-20261212T230920Z/bench.json` |
| Non-regression applications DSIG | **FAIL** | 2/4 essais PASS ; run-20261212T070601Z : coderoute-guinee, geovision ; run-20261212T220145Z : coderoute-guinee | `run-20261212T230920Z/nonreg-verdict.json` |
| RAG : rappel@3 (bge-m3) | **NON MESURE** | evaluation metier non executee | `evidence/business-20261212T224735Z.json` |
| Sauvegarde chiffree + restauration isolee | **NON MESURE** | aucun test de restauration | `-` |

**Decision : NO-GO** - tout critere FAIL ou NON MESURE est bloquant.

## Maturite par objectif

| Objectif | Declare | Mesure | Justification |
|---|---|---|---|
| Socle Ultra-Lite | 70 | **70** | migration non executee |
| Inference locale Qwen3 0.6B | 10 | **60** | execute et mesure sur le VPS, criteres GO non tous atteints |
| V03 PostgreSQL, RLS, migrations | 70 | **70** | hors perimetre de mesure de cette qualification |
| V04 File, worker, cache | 70 | **70** | hors perimetre de mesure de cette qualification |
| V05 Documents / OCR | 60 | **60** | OCR non mesure sur le VPS |
| V06 RAG | 55 | **55** | pas d'evaluation rappel@k reussie |
| V07/V10 ML | 50 | **50** | dsig_ml non evalue |
| V08/V09 Voix, vision | 25 | **25** | hors perimetre de mesure de cette qualification |
| Securite / DevSecOps | 70 | **70** | hors perimetre de mesure de cette qualification |
| Integrations DSIG | 30 | **30** | hors perimetre de mesure de cette qualification |
| Exploitation (sauvegarde, rollback, restauration) | 35 | **35** | aucune restauration reussie |
| Licences commerciales | 65 | **65** | hors perimetre de mesure de cette qualification |

**Score declare : 51/100 - score fonde sur les preuves : 55/100.**

Le niveau 95-99 exige production supervisee, restauration en conditions reelles, client reel et audit externe : il ne peut pas etre atteint par des tests seuls.
