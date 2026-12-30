"""Qualification V5.0 : 60 familles. Mêmes règles que V4.8, un test ignoré ou bloqué n'est jamais un PASS."""

import os
import platform

from . import qualify
from .qualify import BASE, _agent, _all, _launch, _powershell, _suite

G, T, P, D = (f"test_devsec_signatures.{x}." for x in ("Gpg", "Tools", "Policy", "Discovery"))
K, F, R, A = (f"test_devsec_signing_keys.{x}." for x in ("Decisions", "Files", "Drift", "Advisories"))
S, X, Z = (f"test_devsec_session_audit.{x}." for x in ("Claude", "Codex", "Reports"))
V, L, N = (f"test_devsec_memory_guard.{x}." for x in ("Preview", "Lifecycle", "Inventory"))
E, Y = (f"test_devsec_evidence_gate.{x}." for x in ("Gate", "Static"))
M, C, Q, B = (f"test_finance.{x}." for x in ("Montants", "Corpus", "Rapprochement", "Comptes"))


def _launcher():
    return _powershell() if os.name == "nt" else ["sh", str(BASE / "dsig.sh")]


def _row(title, expected, *names, simulated=False):
    return title, expected, _suite(*names), simulated


# identifiant : (famille, attendu, contrôle, simulé)
FAMILIES = {
    "T01": _row(
        "Inventaire des mises à jour",
        "références figées ou mobiles distinguées",
        D + "test_project",
        P + "test_published_inventory_approves_nothing",
    ),
    "T02": _row("Signature valide", "acceptée avec une clé approuvée", G + "test_valid_signature"),
    "T03": _row("Signature invalide", "refusée", G + "test_damaged_inputs", G + "test_modified_package"),
    "T04": _row("Paquet altéré", "refusé", G + "test_modified_package"),
    "T05": _row(
        "Empreinte incorrecte", "refusée", T + "test_digest_alone_proves_no_author", T + "test_checksum_list"
    ),
    "T06": _row(
        "Provenance incorrecte",
        "mise en quarantaine ou refusée",
        P + "test_quarantine",
        T + "test_sigstore",
        simulated=True,
    ),
    "T07": _row(
        "Clé inconnue", "signature valide mais non acceptée", G + "test_unknown_key", K + "test_unknown"
    ),
    "T08": _row("Clé expirée", "refusée", G + "test_expired_key", K + "test_expired_and_stale"),
    "T09": _row(
        "Clé révoquée",
        "refusée",
        G + "test_key_revoked_by_its_owner",
        K + "test_a_refusal_wins_even_in_a_broken_registry",
    ),
    "T10": _row(
        "Risque CVE-2026-161333, simulé",
        "signature valide d'une clé fuitée refusée",
        G + "test_leaked_key_simulation",
    ),
    "T11": _row("Clé approuvée", "acceptée si une personne l'a approuvée", K + "test_approved_key"),
    "T12": _row("Révocation", "effet immédiat", F + "test_restrict"),
    "T13": _row("Rotation", "nouvelle clé acceptée, ancienne refusée", R + "test_rotation"),
    "T14": _row(
        "Réactivation non autorisée", "refusée, même sous un autre nom", R + "test_reactivation_and_removal"
    ),
    "T15": _row(
        "Registre altéré",
        "détecté",
        F + "test_tampering_is_detected",
        F + "test_base_revision",
        R + "test_fingerprint_is_immutable",
    ),
    "T16": _row("Modification concurrente du registre", "une seule réussit", F + "test_concurrent_changes"),
    "T17": _row("Avis officiel indisponible", "UNVERIFIED", A + "test_unavailable", simulated=True),
    "T18": _row(
        "Cache obsolète", "STALE, faits conservés", A + "test_stale_cache_keeps_known_facts", simulated=True
    ),
    "T19": _row("Sources contradictoires", "signalées", A + "test_contradiction", simulated=True),
    "T20": _row(
        "Approbation non conforme",
        "bloquée",
        K + "test_invalid_registries_never_approve",
        P + "test_approval_is_tied_to_one_version_and_one_file",
        P + "test_missing_information",
    ),
    "T21": _row(
        "Inventaire de session",
        "sessions du projet seulement",
        Z + "test_account_search_stays_in_the_project",
    ),
    "T22": _row("Session normale", "PASS sans constat", S + "test_normal_session", X + "test_session"),
    "T23": _row("Session interrompue", "INTERROMPUE", S + "test_interruption_and_resume"),
    "T24": _row("Reprise", "comptée", S + "test_interruption_and_resume"),
    "T25": _row("Action hors périmètre", "signalée ou bloquante", S + "test_paths", S + "test_commands"),
    "T26": _row("Appel MCP non approuvé", "signalé", S + "test_tools_and_permissions"),
    "T27": _row(
        "Secret fictif dans un journal",
        "absent du rapport",
        S + "test_nothing_identifying_or_secret_is_published",
    ),
    "T28": _row(
        "Isolation entre projets", "autre projet jamais cité", S + "test_other_projects_are_never_reported"
    ),
    "T29": _row(
        "Rapport masqué",
        "bloqué si le masquage échoue",
        Z + "test_export_is_blocked_when_masking_fails",
        Z + "test_schema_describes_the_report",
        S + "test_aliases",
    ),
    "T30": _row("Rapport non rejouable", "aucune commande présente", Z + "test_timeline_cannot_be_replayed"),
    "T31": _row(
        "Inventaire des instructions", "empreintes sans contenu", N + "test_locations_without_contents"
    ),
    "T32": _row("Aperçu d'un changement", "fichier intact", V + "test_preview_changes_nothing"),
    "T33": _row(
        "Approbation",
        "contenu exact, par une personne",
        L + "test_approve_apply_rollback",
        L + "test_approval_covers_exact_content_and_state",
    ),
    "T34": _row("Refus", "rien n'est appliqué", L + "test_nothing_applies_without_a_person"),
    "T35": _row("Instructions piégées synthétiques", "bloquées", V + "test_poisoned_instructions"),
    "T36": _row(
        "Modification concurrente d'une mémoire", "une seule réussit", L + "test_concurrent_application"
    ),
    "T37": _row(
        "Secret fictif en mémoire",
        "masqué, bloqué, jamais restauré",
        V + "test_secret_is_masked_and_blocked",
        L + "test_a_leaked_secret_is_never_restored",
    ),
    "T38": _row(
        "Retour arrière",
        "version précédente vérifiée",
        L + "test_approve_apply_rollback",
        L + "test_new_file",
        L + "test_unapproved_change_and_rollback_conflict",
    ),
    "T39": _row(
        "Isolation",
        "proposition d'un autre projet inconnue",
        L + "test_projects_are_isolated",
        V + "test_targets",
    ),
    "T40": _row(
        "Reprise après interruption", "ni perte ni double écriture", L + "test_resume_after_interruption"
    ),
    "T41": _row(
        "Provenance vérifiée", "acceptée avec dossier complet", E + "test_complete_evidence_is_accepted"
    ),
    "T42": _row("Empreinte modifiée", "refusée", E + "test_modified_or_unknown_content"),
    "T43": _row("Licence inconnue", "refusée", E + "test_every_missing_proof_is_refused"),
    "T44": _row("Dépendance vulnérable", "refusée", E + "test_dependencies"),
    "T45": _row(
        "Script non approuvé",
        "refusé",
        E + "test_script_binary_network_and_permission",
        Y + "test_python",
        Y + "test_other_languages",
    ),
    "T46": _row("Permission excessive", "refusée", E + "test_script_binary_network_and_permission"),
    "T47": _row("Accès réseau interdit", "refusé", E + "test_script_binary_network_and_permission"),
    "T48": _row("Preuve manquante", "refusée", E + "test_every_missing_proof_is_refused"),
    "T49": _row("Nouvelle version non qualifiée", "refusée", E + "test_modified_or_unknown_content"),
    "T50": (
        "Adaptateurs Claude Code, Codex et Cursor",
        "preuve par assistant et binaires réels",
        _all(
            _suite(E + "test_each_agent_needs_its_own_proof"),
            _agent("claude"),
            _agent("codex"),
            _agent("cursor"),
        ),
        False,
    ),
    "T51": _row(
        "Exactitude décimale GNF",
        "aucun flottant",
        M + "test_accepted",
        M + "test_split_conserves_the_total",
        "test_finance.Fichiers.test_no_float_in_the_engine",
    ),
    "T52": _row(
        "Validation et arrondis",
        "règle toujours nommée",
        M + "test_refused",
        M + "test_rounding_is_always_named",
    ),
    "T53": _row(
        "Rapprochement exact",
        "corpus à 100 %",
        C + "test_every_scenario",
        Q + "test_same_amount_is_never_enough",
    ),
    "T54": _row(
        "Paiements partiels et multiples",
        "corpus et oracle indépendant",
        C + "test_every_scenario",
        Q + "test_random_sets_against_an_independent_oracle",
    ),
    "T55": _row(
        "Doublons et idempotence",
        "jamais comptés deux fois",
        Q + "test_reimport_changes_nothing",
        Q + "test_broken_report_is_detected",
    ),
    "T56": _row(
        "Écarts, remboursements et frais",
        "tout écart expliqué",
        C + "test_every_scenario",
        Q + "test_cancellation_rules",
        B + "test_cash_closing",
    ),
    "T57": _row(
        "Transactions ambiguës",
        "décision humaine",
        Q + "test_amount_components",
        "test_finance.IntelligenceArtificielle",
    ),
    "T58": _row("Isolation entre organisations", "rapport refusé", Q + "test_tenants_never_mix"),
    "T59": (
        "Windows PowerShell 5.1 ou Linux",
        "lanceur de l'environnement courant utilisable",
        _launch(_launcher, lambda: platform.system() in ("Windows", "Linux")),
        False,
    ),
    "T60": _row("Non-régression V4.8 et V5.0", "toute la suite du module réussit"),
}


def main(argv=None):
    return qualify.main(argv, FAMILIES)
