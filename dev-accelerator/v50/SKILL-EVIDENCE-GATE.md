# Porte des skills

Un skill est accepté seulement si **les deux** sont vrais :

1. le registre V4.8 ([TRUSTED-SKILLS-REGISTRY.json](../v48/TRUSTED-SKILLS-REGISTRY.json)) le déclare APPROVED avec la
   même empreinte ;
2. son dossier ([SKILL-REVIEW-EVIDENCE.json](SKILL-REVIEW-EVIDENCE.json)) est complet : source, commit, version,
   empreinte, licence, revue, dépendances auditées, tests avec preuve, risques, approbation humaine et échéance.

Tout changement de contenu change l'empreinte et annule donc l'acceptation. Avec `--assistant`, la compatibilité doit
aussi être prouvée pour cet assistant-là. Une signature GitHub vérifiée n'entre pas en compte.

```
python dev-accelerator/dsig.py skills review DOSSIER     # lecture statique
python dev-accelerator/dsig.py skills qualify            # catalogue DSIG
```

## État au 30 décembre 2026 : aucun skill accepté

- **20 skills DSIG** : contenu lu, aucun script, aucun accès réseau. Il manque la licence, des tests d'usage et
  l'approbation d'une personne. C'est voulu : l'outil ne s'approuve pas lui-même.
- **4 skills communautaires**, lus dans le catalogue `agentic-awesome-skills` v23.8.0, jamais installés ni exécutés :

| Skill | Constat | Décision |
|---|---|---|
| ward-audit | exige un binaire Rust tiers qui lit tous les journaux ; dépôt créé le 18 décembre 2026 | rejeté, couvert par `session_audit.py` |
| membridge | outil tiers qui écrit dans les mémoires ; dépôt créé le 25 décembre 2026 ; licence du skill non indiquée | rejeté, couvert par `memory_guard.py` |
| d365-prototype-skill | télécharge un moteur tiers | rejeté, aucun projet Dynamics 365 |
| upi-statement-reconciler | calculs faits par le modèle, format bancaire indien | rejeté, couvert par le moteur financier |

Aucun code n'a été repris de ces projets.

## Limites

- Couvre les skills avec `SKILL.md`. Plugins, crochets et serveurs MCP sont refusés ici ; les serveurs MCP relèvent
  de `dsig.py mcp verify`.
- Python est analysé par son arbre syntaxique, les autres langages par motifs. Un code qui cherche à se cacher peut
  passer : la revue humaine reste obligatoire.
- La porte répond à qui l'appelle. Elle n'empêche pas de copier un skill à la main dans un projet.
