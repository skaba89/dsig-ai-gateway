"""Contre-épreuve : chaque protection retirée doit faire échouer au moins un scénario."""

import subprocess
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
SABOTAGES = [
    ("doublon non détecté", "recepteur.py", 'if deja["empreinte"] != contrat.empreinte(e):', "if False:"),
    ("verrou de réception retiré", "recepteur.py",
     """db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{tenant}{p['source_ref']}",))""",
     "pass"),
    ("verrou de préparation retiré", "recepteur.py",
     'db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (str(tenant),))', "pass"),
    ("établissement non comparé", "recepteur.py", 'if evenement["tenant_id"] != str(tenant):', "if False:"),
    ("séparation RLS retirée", "recepteur.py", "ALTER TABLE {t} FORCE ROW LEVEL SECURITY;", ""),
    ("clé révoquée acceptée", "recepteur.py", "if acces is None or not acces[1]:", "if acces is None:"),
    ("annulation non comparée", "recepteur.py", "if any(origine[k] != annulation[k]", "if False and any(origine[k] != 0"),
    ("annulation jamais réveillée", "recepteur.py", "AND etat<>'ACCEPTE'\"\"\",\n                (tenant,",
     "AND false\"\"\",\n                (tenant,"),
    ("signature ignorée", "recepteur.py", "if not hmac.compare_digest(", "if False and not hmac.compare_digest("),
    ("précontrôle Kora ignoré", "recepteur.py", "if not rapport.valid:", "if False:"),
    ("même personne acceptée", "recepteur.py", "AND etat='PREPARE' AND auteur<>%s", "AND etat='PREPARE' AND %s<>''"),
    ("centimes acceptés", "contrat.py", "[1-9][0-9]{0,13}\"", "[1-9][0-9]{0,13}(\\.[0-9]+)?\""),
    ("nombre JSON accepté", "contrat.py", 'raise Refus("nombre_json")', "return str(_)"),
    ("champ libre accepté", "contrat.py", "set(p) != (COMMUN", "not set(p) >= (COMMUN"),
    ("accusé perdu traité en échec définitif", "gsp.py", "ESSAIS_MAX = 5", "ESSAIS_MAX = 1"),
]


def tests():
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", str(ICI), "-c", "/dev/null", "--rootdir", str(ICI), "-p", "no:cacheprovider",
         "-q", "-x", "--tb=no", "-k", "not s16"], capture_output=True, text=True, check=False)


# « sabotages.py 2/5 » : deuxième cinquième, pour répartir la CI.
part, parts = map(int, (sys.argv[1] if len(sys.argv) > 1 else "1/1").split("/"))
survivants = []
for nom, fichier, avant, apres in SABOTAGES[part - 1::parts]:
    chemin = ICI / fichier
    original = chemin.read_text()
    assert original.count(avant) == 1, f"sabotage introuvable : {nom}"
    try:
        chemin.write_text(original.replace(avant, apres))
        resultat = tests()
    finally:
        chemin.write_text(original)
    vu = resultat.returncode == 1
    cause = next((x for x in resultat.stdout.splitlines() if x.startswith(("FAILED", "ERROR"))), resultat.stdout[-200:])
    print("détecté " if vu else "SURVIT  ", nom, "|", cause[:150], flush=True)
    if not vu:
        survivants.append(nom)
assert tests().returncode == 0, "les scénarios doivent redevenir verts"
sys.exit(f"{len(survivants)} sabotage(s) non détecté(s)" if survivants else 0)
