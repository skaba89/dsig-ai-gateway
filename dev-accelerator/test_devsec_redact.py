import base64
import io
import json
import logging
import random
import string
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from devsec import evidence, redact
from devsec.redact import StreamRedactor, redact_exception, redact_git, redact_obj

RNG = random.Random(48)  # noqa: S311 - données synthétiques reproductibles


def fake(size=24, alphabet=string.ascii_letters + string.digits):
    """Secret factice construit à l'exécution : aucun motif complet dans ce fichier."""
    return "Zq7" + "".join(RNG.choice(alphabet) for _ in range(size))


def pem():
    lines = "\n".join(fake(61) for _ in range(4))
    return lines, "-----BEGIN RSA " + "PRIVATE KEY-----\n" + lines + "\n-----END RSA " + "PRIVATE KEY-----\n"


S = fake()
B64 = base64.b64encode
# Chaque cas contient S : il ne doit subsister nulle part, sous aucune forme connue.
CASES = {
    "github": "remote: gh" + "p_" + S,
    "github_pat": "github" + "_pat_" + S,
    "github tronqué": "gh" + "s_" + S[:9] + "…",
    "clé API": "OPENAI_API_KEY=" + "sk-" + S,
    "postgres": f"postgresql://app:{S}@db:5432/x",
    "postgres espace": f"host=db user=app password={S} dbname=x",
    "postgres pgpass": f"PGPASSWORD={S} psql",
    "snowflake": f"SNOWFLAKE_PASSWORD: {S}",
    "snowflake JSON": json.dumps({"account": "ab123", "password": S}),
    "azure stockage": f"DefaultEndpointsProtocol=https;AccountName=x;AccountKey={S}==;EndpointSuffix=x",
    "azure SAS": f"https://x.blob.core.windows.net/c?sv=2025&sig={S}%3D&se=2026",
    "azure client": f"AZURE_CLIENT_SECRET='{S}'",
    "chaîne ADO": f"Server=tcp:db;User ID=sa;Password={S};Encrypt=True",
    "jwt": "ey" + "Jhb" + S + ".ey" + "Jzd" + S + "." + S,
    "jwt secret": f"JWT_SECRET={S}",
    "ssh": f'sshpass -p x ; ssh_passphrase: "{S}"',
    "docker": json.dumps({"auths": {"ghcr.io": {"auth": S}}}),
    "docker env": f"docker run -e DB_PASSWORD={S} image",
    "smtp": f"smtps://user:{S}@smtp.example.invalid:465",
    "smtp var": f"SMTP_PASSWORD = {S}",
    "passerelle DSIG": f"X-API-Key: {S}",
    "passerelle bearer": f"curl -H 'Authorization: Bearer {S}' http://127.0.0.1",
    "sauvegarde": f"RESTIC_PASSWORD={S}",
    "sauvegarde B2": f"B2_APPLICATION_ACCESS_KEY={S}",
    "cookie": f"Cookie: a=1; session={S}; b=2",
    "set-cookie": f'Set-Cookie: sid="{S}"; Path=/; HttpOnly',
    "session": f"session_id={S}",
    "option": f"mysql --password {S} --host db",
    "option égale": f"tool --api-key={S}",
    "url utilisateur": f"fatal: could not read Password for 'http://{S}@127.0.0.1:1'",
    "url double arobase": f"https://user:a@{S}@host/x",
    "url paramètre": f"https://h/x?private_token={S}&page=2",
    "url fragment": f"https://h/x.git#{S}",
    "url encodée": quote(f"https://user:{S}@host/x", safe=""),
    "url encodée deux fois": quote(quote(f"https://user:{S}@host/x", safe=""), safe=""),
    "base64": "data " + B64(f"password={S}".encode()).decode() + " fin",
    "hexadécimal": f"password={S}".encode().hex(),
    "basic": "Authorization: Basic " + B64(f"u:{S}".encode()).decode(),
    "json échappé": json.dumps({"body": json.dumps({"api_key": S})}),
    "json trois niveaux": json.dumps(json.dumps(json.dumps({"api_key": S}))),
    "yaml bloc": f"password: |\n  {S}\n  suite{S}\nhost: db\n",
    "yaml imbriqué": f"db:\n  password: >-\n    {S}\n  host: db\n",
    "guillemets multilignes": f'token = "debut\n{S}\nfin"\n',
    "tronqué": f'{{"password": "{S}',
    "unicode": f"mot de passe été : password={S}é",
    "invisible": f"pass{chr(0x200B)}word={S}",
    "invisible valeur": f"token={S[:9]}{chr(0x200D)}{S[9:]}",
    "windows": f"C:\\Users\\Aïssatou\\app> set API_TOKEN={S}",
    "powershell": f'$env:GITHUB_TOKEN = "{S}"',
    "python": f"config['client_secret'] = '{S}'",
    "ruby": f":password => '{S}'",
    "nombre": "password=" + str(RNG.randrange(10**4, 10**5)) + S,
}
# Informations utiles au diagnostic : le texte doit rester strictement identique.
HARMLESS = [
    "fatal: repository 'https://github.com/skaba89/dsig-ai-gateway.git/' not found",
    "commit f1091bf0c0ffee0123456789abcdef0123456789 (HEAD -> main)",
    "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    r"C:\Users\Aïssatou\Projet été\token.txt introuvable",
    r"C:\Program Files\Git\bin\git.exe",
    "/home/dev/projet/secrets/README.md:12",
    "token_count: 4096",
    "tokens: 128, max_tokens=2048",
    '{"tokens": 12, "password": null}',
    "password must contain at least 12 characters",
    "PASSWORD=${DB_PASSWORD}",
    "password: ${{ secrets.DB }}",
    "def check(token: str) -> bool:",
    "token = get_token()",
    "secret=os.environ['X']",
    "ssh://git@github.com/org/repo.git",
    "git@github.com:org/repo.git",
    "https://docs.example.org/page#section-installation",
    "https://h/x?page=2&sort=asc",
    "tests/test_x.py::Case::test_token PASSED",
    "HTTP 401 Unauthorized",
    "Requires-Python: >=3.11",
    "2026-12-28T08:00:00Z ERROR [worker-3] délai dépassé après 30 s",
    "basic authentication required",
    "Ran 49 tests in 4.400s",
    "http://127.0.0.1:18080/healthz",
    "%USERPROFILE%\\x%20y",
    "std::vector<int>",
    "uuid 123e4567-e89b-12d3-a456-426614174000",
    "author: Équipe DSIG",
    "keyboard: fr",
    "monkey=1",
    "dGVzdCBkZSBjb250ZW51IGJhbmFs",
    "Set-Cookie absent de la réponse",
    "token=42",
    "authority=dsig",
]


def leaks(text, secret=S):
    return [x for x in {*redact.variants(secret), secret[:9]} if x in text]


class Redaction(unittest.TestCase):
    def test_no_synthetic_secret_survives(self):
        for name, text in CASES.items():
            for rule in (redact.redact, redact_git):
                with self.subTest(name, rule=rule.__name__):
                    result = rule(text)
                    self.assertEqual(leaks(result), [], name)
                    self.assertIn("[REDACTED:", result)
                    self.assertEqual(rule(result), result, "seconde passe instable")

    def test_harmless_text_is_untouched(self):
        for text in HARMLESS:
            with self.subTest(text):
                self.assertEqual(redact.redact(text), text)
                if "?page" not in text and "#section" not in text:  # strict : requête et fragment retirés
                    self.assertEqual(redact_git(text), text)

    def test_neighbours_stay_readable(self):
        self.assertIn("db:5432/x", redact.redact(CASES["postgres"]))
        self.assertIn("dbname=x", redact.redact(CASES["postgres espace"]))
        self.assertIn("page=2", redact.redact(CASES["url paramètre"]))
        self.assertIn("host: db", redact.redact(CASES["yaml imbriqué"]))
        self.assertIn(
            "Connection refused",
            redact_git(f"fatal: unable to access 'https://h/r.git?t={S}/': Connection refused"),
        )

    def test_private_key_whole_truncated_and_wrapped(self):
        body, text = pem()
        coded = "\n".join(B64(text.encode()).decode()[i : i + 76] for i in range(0, 400, 76))
        for sample in (text, text[:200], coded):
            result = redact.redact("avant\n" + sample + "\n")
            self.assertTrue(result.startswith("avant\n"))
            for line in [*body.splitlines(), *coded.splitlines()[:-1]]:
                self.assertNotIn(line[:20], result)

    def test_cost_stays_linear_on_hostile_input(self):
        for unit in ("a", "a_", "%41", "https://", "QUFB", 'token="', 'token="a\n', "token ", "-----BEGIN "):
            with self.subTest(unit):
                start = time.monotonic()
                redact_git(unit * (200_000 // len(unit)))
                self.assertLess(time.monotonic() - start, 20)

    def test_known_value_in_every_form(self):
        secret = "é " + S + "/+\n" + fake()
        forms = [secret, quote(secret, safe=""), secret.encode().hex(), json.dumps(secret)]
        forms += [B64(b"x" * n + secret.encode() + b"yz").decode() for n in range(6)]
        for form in forms:
            result = redact.redact("a " + form + " b", [secret])
            self.assertEqual([x for x in redact.variants(secret) if x in result], [])
        self.assertEqual(redact.redact(S.encode(), [S]), "[REDACTED:known]")

    def test_git_urls(self):
        for url in (
            f"https://{S}@h/r.git",
            f"https://u:{S}@h/r.git",
            f"https://h/r.git?{S}",
            f"https://h/r.git#{S}",
            f"ssh://u:{S}@h/r",
            f"//{S}@h/r",
            f"http::{S}@h/r.git",
            f"ext::sh/{S}",
            f"https://h?x=a@{S}",
            f"https::https://{S}@h/r",
            f"https://{S}/a@h/r.git",
        ):
            with self.subTest(url):
                self.assertEqual(leaks(redact.redact_url(url)), [])
                self.assertEqual(leaks(redact_git(f"fatal: unable to access '{url}': refus")), [])
                self.assertEqual(leaks(redact_git(f"origin\t{url} (fetch)\n".encode())), [])
        self.assertEqual(redact.redact_url("ssh://git@h/r"), "ssh://git@h/r")
        self.assertEqual(redact.redact_url("../local"), "../local")


class Structures(unittest.TestCase):
    def test_json_and_opentelemetry(self):
        span = {
            "name": "db.query",
            "attributes": [
                {"key": "db.password", "value": {"stringValue": S}},
                {"key": "http.url", "value": {"stringValue": f"https://{S}@h"}},
                {"key": "http.status_code", "value": {"intValue": 401}},
            ],
        }
        data = {
            "span": span,
            "env": [{"name": "DB_PASSWORD", "value": S}],
            "password": [S],
            "token": None,
            "ok": True,
            "auth": {"user": S},
            S: 1,
            "liste": (f"token={S}", 3),
            "secret": "${SECRET}",
            "octets": f"token={S}".encode(),
        }
        clean = redact_obj(data, [S])
        self.assertEqual(leaks(json.dumps(clean)), [])
        self.assertEqual(clean["span"]["attributes"][2], span["attributes"][2])
        self.assertEqual((clean["token"], clean["ok"], clean["secret"]), (None, True, "${SECRET}"))

    def test_depth_is_bounded(self):
        value = S
        for _ in range(200):
            value = [value]
        self.assertEqual(leaks(json.dumps(redact_obj(value))), [])

    def test_nested_exceptions(self):
        try:
            try:
                raise subprocess.CalledProcessError(
                    128, ["git"], stderr=f"could not read 'https://{S}@h'".encode()
                )
            except subprocess.CalledProcessError as inner:
                raise ValueError(f"password={S}") from inner
        except ValueError as error:
            outer = RuntimeError("échec")
            outer.__cause__ = error
            error.__context__ = outer  # cycle volontaire
            outer.exceptions = (KeyError(f"token={S}"),)
            text = redact_exception(outer)
        self.assertEqual(leaks(text), [])
        for name in ("RuntimeError", "ValueError", "CalledProcessError", "KeyError"):
            self.assertIn(name, text)

    def test_logging(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(redact.RedactingFormatter("%(levelname)s %(message)s"))
        logger = logging.Logger("essai")
        logger.addHandler(handler)
        try:
            raise RuntimeError(f"api_key={S}")
        except RuntimeError:
            logger.exception("échec %s", f"https://{S}@h")
        self.assertEqual(leaks(stream.getvalue()), [])
        self.assertIn("RuntimeError", stream.getvalue())


class Streams(unittest.TestCase):
    def test_any_split_is_safe(self):
        _, key = pem()
        secret = "ligne1" + S + "\nligne2" + fake()
        whole = [x for name, x in CASES.items() if name != "tronqué"]
        text = "debut\n" + "\n".join(whole) + "\n" + key + secret + "\nfin\n"
        for size in (1, 7, 64, 5000):
            with self.subTest(size):
                stream = StreamRedactor(known=[secret], strict=size == 7)
                parts = [stream.feed(text[i : i + size]) for i in range(0, len(text), size)] + [
                    stream.close()
                ]
                result = "".join(parts)
                self.assertEqual(leaks(result), [])
                for line in [*key.splitlines()[1:-1], *secret.splitlines()]:
                    self.assertNotIn(line[:15], result)
                self.assertTrue(result.startswith("debut\n") and result.endswith("fin\n"))

    def test_unclosed_quote_is_masked_then_released(self):
        stream = StreamRedactor()
        first = stream.feed(CASES["tronqué"] + "\n")
        rest = "".join(stream.feed(f"ligne {i}\n") for i in range(40)) + stream.close()
        self.assertEqual((first, leaks(rest)), ("", []))
        self.assertIn("ligne 39", rest)

    def test_ordinary_lines_are_not_delayed(self):
        stream = StreamRedactor()
        self.assertEqual(stream.feed("a\n  retrait\npar"), "a\n  retrait\n")
        self.assertEqual(stream.feed("tiel\n"), "partiel\n")

    def test_overflow_fails_closed(self):
        stream = StreamRedactor(limit=100)
        self.assertEqual(stream.feed("x" * 101), "[REDACTED:overflow]\n")
        self.assertEqual(stream.feed(f"token={S}\n") + stream.close(), "")

    def test_filter_command(self):
        text = "\n".join(CASES.values()) + "\n"
        done = subprocess.run(
            [sys.executable, "-B", "-m", "devsec.redact"],
            input=text.encode(),  # noqa: S603
            capture_output=True,
            cwd=Path(__file__).parent,
        )
        self.assertEqual((done.returncode, leaks(done.stdout.decode())), (0, []))

    def test_main_in_process(self):
        out, source = io.TextIOWrapper(io.BytesIO()), io.TextIOWrapper(io.BytesIO(f"token={S}\nok".encode()))
        with mock.patch("sys.stdin", source), mock.patch("sys.stdout", out):
            self.assertEqual(redact.main(), 0)
        out.flush()
        self.assertEqual(out.buffer.getvalue().decode().splitlines(), ["token=[REDACTED:value]", "ok"])

    def test_run_masks_both_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            code = f"import sys;print('password={S}');sys.stderr.write('https://{S}@h');sys.exit(3)"
            status, out, err = redact.run([sys.executable, "-c", code], cwd=folder)
        self.assertEqual((status, leaks(out + err)), (3, []))
        self.assertEqual(redact.run(["dsig-commande-absente"])[0], 127)
        self.assertEqual(redact.run([sys.executable, "-c", "import time;time.sleep(9)"], timeout=0.2)[0], 124)


class Evidence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "brut"
        (self.source / "sous").mkdir(parents=True)

    def put(self, name, text):
        (self.source / name).write_bytes(text if isinstance(text, bytes) else text.encode())

    def test_export_every_format(self):
        self.put("a.json", json.dumps({"token": S, "texte": f"https://{S}@h", "n": 1}))
        self.put("b.jsonl", json.dumps({"password": S}) + "\n\n" + json.dumps({"n": 2}) + "\n")
        self.put("sous/c.md", f"# Rapport\n\npassword={S}\n")
        self.assertEqual(evidence.verify(self.source), ["a.json", "b.jsonl", "sous/c.md"])
        out = self.root / "x/propre"
        index = evidence.export(self.source, out, [S])
        self.assertEqual(sorted(index), ["a.json", "b.jsonl", "sous/c.md"])
        self.assertEqual(leaks("".join(p.read_text("utf-8") for p in out.rglob("*.*"))), [])
        self.assertEqual(evidence.verify(out), [])
        self.assertEqual(json.loads((out / "a.json").read_text("utf-8"))["n"], 1)

    def test_blocks_without_quoting_content(self):
        for name, data in (
            ("x.png", b"\x89PNG"),
            ("x.json", f'{{"token": "{S}"'.encode()),
            ("x.txt", b"\xff" + S.encode()),
            (f"token={S}.txt", b"ok"),
            ("gros.txt", b"a" * (evidence.MAX_BYTES + 1)),
        ):
            with self.subTest(name[:8]):
                self.put(name, data)
                self.assertEqual(leaks(str(evidence.verify(self.source))), [])
                with self.assertRaises(evidence.ExportBlocked) as stop:
                    evidence.export(self.source, self.root / "propre")
                self.assertEqual(leaks(str(stop.exception)), [])
                self.assertIsNone(stop.exception.__cause__)
                self.assertEqual([p.name for p in self.root.iterdir()], ["brut"], "aucun résidu")
                (self.source / name).unlink()

    def test_blocks_when_masking_fails(self):
        self.put("a.txt", f"valeur {S}")
        with (
            mock.patch("devsec.evidence.redact_git", side_effect=lambda x, k: x + "."),
            self.assertRaises(evidence.ExportBlocked),
        ):
            evidence.export(self.source / "a.txt", self.root / "propre")
        with (
            mock.patch("devsec.evidence.redact_git", side_effect=lambda x, k: x),
            self.assertRaises(evidence.ExportBlocked),
        ):
            evidence.export(self.source, self.root / "propre", [S])
        with mock.patch("os.replace", side_effect=OSError), self.assertRaises(evidence.ExportBlocked):
            evidence.export(self.source, self.root / "propre")

    def test_blocks_links_existing_target_and_empty_folder(self):
        with self.assertRaises(evidence.ExportBlocked):
            evidence.export(self.source, self.root / "propre")
        self.put("a.txt", "ok")
        with self.assertRaises(evidence.ExportBlocked):
            evidence.export(self.source, self.source)
        try:
            (self.source / "lien.txt").symlink_to(self.source / "a.txt")
        except OSError:
            self.skipTest("lien symbolique indisponible")
        with self.assertRaises(evidence.ExportBlocked):
            evidence.export(self.source, self.root / "propre")

    def test_command(self):
        self.put("a.txt", f"token={S}")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            self.assertEqual(evidence.main(["verify", str(self.source)]), 1)
            self.assertEqual(evidence.main(["export", str(self.source), str(self.root / "p")]), 0)
            self.assertEqual(evidence.main(["verify", str(self.root / "p")]), 0)
            self.assertEqual(evidence.main(["export", str(self.source), str(self.root / "p")]), 1)
        self.assertIn("EXPORT BLOQUÉ", err.getvalue())
        self.assertEqual(leaks(out.getvalue() + err.getvalue()), [])


if __name__ == "__main__":
    unittest.main()
