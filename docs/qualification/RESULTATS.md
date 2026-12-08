# Resultats de qualification independante (genere)

Genere par `scripts/qualification/report.py` a partir des fichiers de preuve cites. Ne pas editer a la main.


## GO / NO-GO - activation IA sur le VPS (profil Ultra-Lite)

| Critere | Statut | Detail | Preuve |
|---|---|---|---|
| Qwen3 0.6B : mesures | **NON MESURE** | aucun banc reussi | `-` |
| BGE-M3 : mesures | **NON MESURE** | aucun banc reussi | `-` |
| Reserve 3 Gio preservee (garde-fou) | **NON MESURE** | pas de banc | `-` |
| Non-regression applications DSIG | **NON MESURE** | pas de mesure pendant l'IA | `-` |
| RAG : rappel@3 (bge-m3) | **NON MESURE** | evaluation metier non executee | `-` |
| Sauvegarde chiffree + restauration isolee | **NON MESURE** | aucun test de restauration | `-` |

**Decision : NO-GO** - tout critere FAIL ou NON MESURE est bloquant.

## Maturite par objectif

| Objectif | Declare | Mesure | Justification |
|---|---|---|---|
| Socle Ultra-Lite | 70 | **70** | migration non executee |
| Inference locale Qwen3 0.6B | 10 | **10** | aucune mesure |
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

**Score declare : 51/100 - score fonde sur les preuves : 51/100.**

Le niveau 95-99 exige production supervisee, restauration en conditions reelles, client reel et audit externe : il ne peut pas etre atteint par des tests seuls.
