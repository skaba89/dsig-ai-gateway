# Décision GO / NO-GO (2026-12-08)

| Décision | Verdict | Conditions / raison |
|---|---|---|
| Exécuter `scripts/00-audit-vps.sh` sur le VPS | **GO** | lecture seule, ne modifie rien |
| Installer/mettre à jour le profil **Ultra-Lite** sur le VPS, écoute 127.0.0.1 seulement | **GO conditionnel** | autorisation explicite DSIG ; audit fait ; `10-backup.sh` exécuté ; RAM disponible ≥ 3 Gio ; arrêt si `14-qualification.sh` ≠ PASS |
| Exposer la Gateway via Caddy à des applications DSIG | **NO-GO** | inférence non qualifiée ; modification de Caddy non validée |
| Profil **Enterprise** (PostgreSQL, Valkey, worker) sur le VPS | **NO-GO** | non qualifié en environnement isolé ; RAM partagée avec les autres applications |
| Worker **ML** sur le VPS | **NO-GO** | désactivé par défaut ; aucune donnée réelle |
| Voix / vision | **NO-GO** | contrats seulement |
| Données sensibles (santé : GuineaCare ; mineurs : Gestion Scolaire Pro) | **NO-GO** | validation juridique et DPIA préalables |
| Commercialisation | **NO-GO** | maturité 51/100 ; aucune qualification en conditions réelles ; licences de modèles à valider juridiquement |
| Guinée Logistique | **NO-GO** | intégration suspendue (décision DSIG) |

## Situation des branches

- `integration/v03-v10` : tous les lots fusionnés, CI verte sur `32a4669`.
- `main` : a reçu les PR #5 et #7 (fusionnées depuis le compte DSIG pendant la
  campagne) ; **ne contient pas encore** V07/V10, sécurité, V08/V09, intégrations
  ni les correctifs d'image (CVE). Une PR `integration/v03-v10 → main` est à
  décider par DSIG. Aucune chaîne de déploiement n'est reliée à `main`.
