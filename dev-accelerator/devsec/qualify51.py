"""Qualification V5.1 : 80 familles. Un test ignoré, bloqué ou non exécuté n'est jamais un PASS."""

import json
import os
import platform
import shutil

from . import install_lab, qualify
from .qualify import BASE, Outcome, _agent, _all, _launch, _powershell, _suite

A, D, V, F = (f"test_devsec_quarantine.{x}." for x in ("Advisory", "Decisions", "Validation", "Files"))
P, J, C = (f"test_devsec_pydeps.{x}." for x in ("Inventory", "Judgement", "Command"))
K, N, R, M = (f"test_devsec_mcp_identity.{x}." for x in ("Classes", "Names", "Provenance", "Admission"))
W, Z, S, G = (f"test_devsec_install.{x}." for x in ("Wheel", "Archive", "Source", "Guard"))
E, T, U = (f"test_devsec_import_guard.{x}." for x in ("Reading", "Trial", "Surface"))
B, L, X = (f"test_devsec_mcp_auth.{x}." for x in ("Tokens", "Server", "Exposure"))
Y, Q, H = (f"test_devsec_py_inventory.{x}." for x in ("Project", "Account", "PowerShell"))
LV, SC = (f"test_devsec_incidents.{x}." for x in ("Classification", "Scope"))


def _launcher():
    return _powershell() if os.name == "nt" else ["sh", str(BASE / "dsig.sh")]


def _row(title, expected, *names, simulated=True):
    """Les données d'essai sont synthétiques : la colonne « simulé » le dit, sauf mesure réelle."""
    return title, expected, _suite(*names), simulated


def _lab(options):
    """Lit le rapport du laboratoire d'installation, produit à part avec le réseau fermé."""
    path = options.labo / "installation.json" if options.labo else None
    if not path or not path.is_file():
        raise Outcome("NOT_TESTED", "laboratoire d'installation non exécuté dans cet environnement")
    data = json.loads(path.read_text("utf-8"))
    if data.get("code_sha256") != install_lab.fingerprint():
        raise Outcome("NOT_TESTED", "rapport du laboratoire produit par une autre version du code")
    rows = data["installation"]
    bad = [x["cas"] for x in rows if not x["ok"]]
    if bad or not rows:
        raise Outcome("FAIL", f"{len(bad)} cas en échec : {'; '.join(bad)[:300]}")
    return f"{len(rows)} mesures réelles avec pip, réseau fermé"


_lab.command = "unshare -n python -m devsec.install_lab --sortie installation.json"


def _shell(_):
    """Le script PowerShell a-t-il tourné pour de vrai ? Sous Linux sans pwsh, ce n'est pas testé."""
    if not (shutil.which("powershell.exe") or shutil.which("pwsh")):
        raise Outcome("NOT_TESTED", f"PowerShell absent de cet environnement {platform.system()}")
    return _suite(H.rstrip("."))(_)


_shell.command = "python -m unittest test_devsec_py_inventory.PowerShell"


def _everything(_):
    """Toute la suite. Un test ignoré ici tourne peut-être sur l'autre système, mais ce n'est pas un PASS."""
    text = _suite()(_)
    if not text.endswith(" 0 ignorés"):
        raise Outcome("SKIP", f"{text} dans cet environnement {platform.system()}")
    return text


_everything.command = _suite().command

FAMILIES = {
    "T01": _row(
        "Inventaire Python",
        "manifestes, verrous, workflows et images lus",
        P + "test_requirements",
        P + "test_workflows_and_dockerfiles",
        P + "test_other_names_mcp_and_pipfile",
        P + "test_pyproject",
    ),
    "T02": _row(
        "Normalisation",
        "toute graphie reconnue",
        P + "test_normalization",
        D + "test_blocked_whatever_the_spelling",
    ),
    "T03": _row(
        "Dépendance approuvée",
        "admise si version, empreinte et personne concordent",
        J + "test_incorrect_hash_and_approval",
        D + "test_approval_is_tied_to_version_hash_and_date",
    ),
    "T04": _row("Dépendance interdite", "refusée", D + "test_published_registry", C + "test_actions"),
    "T05": _row(
        "Version affectée", "signalée", J + "test_affected_and_unaffected_versions", D + "test_versions"
    ),
    "T06": _row("Version non affectée", "aucun faux refus", J + "test_affected_and_unaffected_versions"),
    "T07": _row("Transitive interdite", "refusée, parents nommés", P + "test_locks_name_transitive_parents"),
    "T08": _row(
        "Empreinte incorrecte",
        "refusée",
        J + "test_incorrect_hash_and_approval",
        D + "test_known_archive_under_another_name",
    ),
    "T09": _row(
        "Avis indisponible",
        "INCONNU, jamais sain",
        C + "test_unavailable_advisories",
        J + "test_unknown_is_never_clean",
    ),
    "T10": _row(
        "Faux positif et inventaire incomplet",
        "incertitude signalée",
        P + "test_broken_file_is_never_an_absence",
        J + "test_exposure",
    ),
    "T11": _row("Identité vérifiée", "classe avec attestation", K + "test_verified_identities"),
    "T12": _row(
        "Éditeur inconnu",
        "UNVERIFIED, pas malveillant",
        K + "test_unknown_publisher_is_unverified_not_malicious",
    ),
    "T13": _row("Dépôt contradictoire", "SUSPICIOUS", K + "test_contradictory_repository"),
    "T14": _row("Nom similaire", "signalé", N + "test_similar_names", N + "test_distance"),
    "T15": _row("Affiliation non démontrée", "SUSPICIOUS ou UNVERIFIED", K + "test_unproven_affiliation"),
    "T16": _row("Version non verrouillée", "refusée", M + "test_unapproved_configurations"),
    "T17": _row("Provenance incorrecte", "SUSPICIOUS", K + "test_incorrect_provenance", R[:-1]),
    "T18": _row("Empreinte MCP incorrecte", "SUSPICIOUS", K + "test_incorrect_hash"),
    "T19": _row("Configuration non approuvée", "refusée", M + "test_unapproved_configurations"),
    "T20": _row("Approbation humaine", "jamais automatique", M + "test_approval_stays_human"),
    "T21": _row("Wheel synthétique", "aucun constat", W + "test_harmless_wheel"),
    "T22": _row(
        "Archive source",
        "relecture exigée ou refus",
        S + "test_harmless_source_still_needs_review",
        S + "test_setup_script",
    ),
    "T23": _row("Dépendance de construction interdite", "refusée", S + "test_forbidden_build_dependency"),
    "T24": _row(
        "Métadonnées incohérentes", "refusées", W + "test_metadata_must_match_the_name", W + "test_record"
    ),
    "T25": _row("Fichier .pth", "code au démarrage refusé", W + "test_startup_code"),
    "T26": _row("Point d'entrée non approuvé", "à relire", W + "test_entry_points_native_code_and_data"),
    "T27": _row(
        "Chemin invalide", "refusé", Z + "test_invalid_paths", Z + "test_links_duplicates_and_encryption"
    ),
    "T28": _row("Limite de décompression", "refus avant épuisement", Z + "test_decompression_limits"),
    "T29": _row(
        "Refus avant installation",
        "aucune commande lancée",
        G + "test_refusal",
        G + "test_everyday_commands_do_not_slip_through",
        G + "test_malformed_registry_refuses",
        G + "test_assistant_hook",
        G + "test_isolated_install_refuses_quarantined_pins",
    ),
    "T30": ("Qualification isolée", "comportement réel de pip mesuré", _lab, False),
    "T31": _row("Import normal", "OK", T + "test_normal_import", simulated=False),
    "T32": _row("Effet autorisé", "observé et accepté", T + "test_allowed_effect", simulated=False),
    "T33": _row("Effet interdit", "arrêté", T + "test_hidden_effect_is_stopped_at_run_time", simulated=False),
    "T34": _row("Module non approuvé", "jamais exécuté", T + "test_unapproved_content_is_never_run"),
    "T35": _row(
        "Masquage local",
        "signalé",
        U + "test_local_shadowing",
        E + "test_a_fake_standard_module_hides_nothing",
    ),
    "T36": _row(
        "Chemin de résolution inattendu",
        "signalé",
        U + "test_local_shadowing",
        U + "test_a_file_outside_the_import_path_hides_nothing",
        W + "test_unusual_install_folders",
    ),
    "T37": _row("Import transitif interdit", "suivi et signalé", E + "test_effects_in_sibling_modules"),
    "T38": _row("Personnalisation Python", "signalée", U + "test_python_customization"),
    "T39": _row("Délai dépassé", "processus arrêté", T + "test_timeout_error_and_crash", simulated=False),
    "T40": _row(
        "Refus avant exécution",
        "aucun marqueur écrit",
        T + "test_forbidden_effect_is_refused_before_execution",
    ),
    "T41": _row("Authentification valide", "acceptée", B + "test_valid_authentication"),
    "T42": _row("Authentification absente", "401", B + "test_missing_authentication"),
    "T43": _row("Jeton expiré", "401", B + "test_invalid_tokens"),
    "T44": _row("Audience incorrecte", "401", B + "test_invalid_tokens"),
    "T45": _row("Portée insuffisante", "403", B + "test_scopes"),
    "T46": _row("Écriture refusée", "403", B + "test_write_is_refused_without_its_own_scope"),
    "T47": _row(
        "Isolation entre sessions",
        "identifiant volé inutile",
        L + "test_sessions_are_bound_to_the_authenticated_user",
    ),
    "T48": _row(
        "Exposition réseau non conforme",
        "bloquée",
        X + "test_compose",
        X + "test_compose_forms_that_hid_a_port",
        X + "test_declared_servers",
        X + "test_published_ports",
    ),
    "T49": _row("Limitation des requêtes", "429", B + "test_rate_limits"),
    "T50": _row(
        "Absence de fuite de secrets", "ni réponse ni journal", L + "test_no_secret_in_answers_or_logs"
    ),
    "T51": _row("Ajout au registre", "entrée valide", F + "test_add"),
    "T52": _row("Déduplication", "doublon refusé", F + "test_duplicates"),
    "T53": _row(
        "Blocage",
        "effectif sur toutes les portes",
        D + "test_a_local_exception_never_readmits",
        G + "test_refusal",
        G + "test_isolated_install_refuses_quarantined_pins",
        W + "test_hash_and_quarantine",
        W + "test_dependencies",
        K + "test_refused_by_a_registry",
    ),
    "T54": _row("Transition invalide", "refusée", F + "test_invalid_transitions", V + "test_history"),
    "T55": _row("Modification concurrente", "une seule réussit", F + "test_concurrent_changes"),
    "T56": _row("Sources contradictoires", "signalées", A + "test_contradiction"),
    "T57": _row("Cache obsolète", "STALE, faits gardés", A + "test_stale_cache_keeps_the_facts"),
    "T58": _row(
        "Réapprobation interdite",
        "refusée",
        F + "test_malicious_package_is_never_reapproved",
        F + "test_weakening_is_detected_even_in_a_pull_request",
    ),
    "T59": _row("Plan de remédiation", "non exécuté", F + "test_remediation_plan_runs_nothing"),
    "T60": _row(
        "Historique",
        "complet et immuable",
        V + "test_history",
        F + "test_weakening_is_detected_even_in_a_pull_request",
        "test_devsec_quarantine.Command.test_a_refusal_is_never_lifted_without_a_person",
    ),
    "T61": _row("Python absent", "signalé sans erreur", Y + "test_no_python_at_all"),
    "T62": _row(
        "Plusieurs interpréteurs", "listés, jamais lancés", Y + "test_several_interpreters_are_listed_not_run"
    ),
    "T63": _row("Environnement virtuel", "lu", Y + "test_virtual_environment_with_spaces_and_accents"),
    "T64": _row("Environnement uv synthétique", "lu", Q + "test_tools_and_caches"),
    "T65": _row("Cache non accessible", "inventaire partiel", Q + "test_inaccessible_cache"),
    "T66": _row(
        "Métadonnées corrompues", "signalées", Y + "test_corrupted_metadata_makes_the_inventory_partial"
    ),
    "T67": _row("Chemin avec espaces", "lu", Y + "test_virtual_environment_with_spaces_and_accents"),
    "T68": _row("Accents", "lus", Y + "test_virtual_environment_with_spaces_and_accents"),
    "T69": _row("Permission refusée", "signalée", Y + "test_denied_folder", Y + "test_real_denied_folder"),
    "T70": _row(
        "Inventaire partiel",
        "jamais déclaré propre",
        Y + "test_corrupted_metadata_makes_the_inventory_partial",
        Y + "test_environments_that_were_missed",
    ),
    "T71": _row("Classification", "cinq niveaux", LV[:-1]),
    "T72": _row("Dépendance fictive interdite", "détectée", SC + "test_scope_of_a_refused_dependency"),
    "T73": _row("Périmètre", "fichiers et environnements nommés", SC + "test_scope_of_a_refused_dependency"),
    "T74": _row(
        "Préservation des preuves", "originaux intacts", SC + "test_evidence_is_masked_and_never_overwritten"
    ),
    "T75": _row(
        "Masquage des secrets synthétiques", "aucune valeur", SC + "test_secrets_are_located_never_read"
    ),
    "T76": _row("Plan de remédiation d'incident", "non exécuté", SC + "test_plan"),
    "T77": _row("Plan de reconstruction", "complet", SC + "test_plan", SC + "test_synthetic_exercise"),
    "T78": (
        "Windows PowerShell 5.1 ou Linux",
        "lanceur de l'environnement courant, script sans Python sous Windows",
        _all(
            _launch(_launcher, lambda: platform.system() in ("Windows", "Linux")),
            *([_shell] if os.name == "nt" else []),
        ),
        False,
    ),
    "T79": (
        "Claude Code, Codex et Cursor",
        "crochet par contrat et binaires réels",
        _all(_suite(G + "test_assistant_hook"), _agent("claude"), _agent("codex"), _agent("cursor")),
        False,
    ),
    "T80": (
        "Non-régression V4.8, V4.9, V5.0 et V5.1",
        "toute la suite réussit, aucun test ignoré",
        _everything,
        False,
    ),
}


def main(argv=None):
    return qualify.main(argv, FAMILIES)
