"""Masquage des secrets avant émission, stockage ou transmission. Fermé en cas de doute.

redact() vise tout texte. redact_git() est plus stricte pour les sorties de Git, où une URL peut porter un
jeton dans l'utilisateur, la requête ou le fragment (GHSA-wmqp-mjqx-wrvr).
"""

import base64
import binascii
import json
import logging
import re
import shutil
import subprocess
import sys
from urllib.parse import quote, unquote

LIMIT = 1_000_000  # au-delà, un flux sans frontière sûre est abandonné plutôt qu'émis sans contrôle
DEPTH = 60
HELD_LINES = 20

# Nom terminé par un mot sensible : « token_count » et « tokens » restent lisibles.
_WORD = (
    r"passw(?:or)?d|passwd|pwd|passphrase|secret|token|api[_-]?key|access[_-]?key|account[_-]?key|"
    r"private[_-]?key|signing[_-]?key|encryption[_-]?key|secret[_-]?key|"
    r"credentials?|authorization|cookie|session[_-]?id|sid|jwt|dsn|auth|sig"
)
_NAME = (
    rf"(?:[A-Za-z0-9_.-]{{0,200}}[_.-])?(?:{_WORD})|"
    r"[A-Za-z0-9_]{0,200}(?:Password|Secret|Token|ApiKey|PrivateKey|AccessKey|AccountKey)"
)
_FULL = re.compile(rf"(?:{_NAME}|pass)\Z", re.I)
_SHORT = re.compile(r"(?i)(?:auth|sig|sid|cookie|credentials?)\Z")
# Valeurs qui ne sont pas un secret : vides, booléens, références à une variable, déjà masquées.
_PLAIN = re.compile(
    r"(?:none|null|true|false|undefined|nil|\*+|x{3,}|\$[A-Z_][A-Z0-9_]*|%[A-Z_][A-Z0-9_]*%|"
    r"\$\{[A-Za-z_][^}]*\}?|\$\{\{[^}]*(?:\}\})?|<[a-z][a-z _-]*>|\[REDACTED:.*)\Z",
    re.I | re.S,
)
_CODE = re.compile(
    r"(?:str|int|bool|bytes|string|number|any|[a-z_][\w.]*\([^()]*\)?|"
    r"os\.environ.*|process\.env.*)\Z"
)
_PEM_OPEN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_PEM_END = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_PEM = re.compile(rf"{_PEM_OPEN.pattern}.*?(?:{_PEM_END.pattern}|\Z)", re.S)
_INVISIBLE = re.compile(
    "[" + "".join(map(chr, (0xAD, 0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x2060, 0xFEFF))) + "]"
)
_SHAPES = [
    (kind, re.compile(rule))
    for kind, rule in (
        ("github", r"\bgh[pousr]_[A-Za-z0-9]{4,}|\bgithub_pat_\w{4,}"),
        ("gitlab", r"\bglpat-[\w-]{6,}"),
        ("aws", r"\b(?:AKIA|ASIA)[0-9A-Z]{8,}"),
        (
            "api-key",
            r"\bsk-[A-Za-z0-9_-]{8,}|\bAIza[\w-]{12,}|\bxox[abeprs]-[\w-]{8,}|\bnpm_[A-Za-z0-9]{12,}|"
            r"\bpypi-[\w-]{16,}|\bhf_[A-Za-z0-9]{12,}|\bdckr_pat_[\w-]{8,}|\bK00\d[\w/+]{20,}",
        ),
        ("jwt", r"\beyJ[\w-]{8,}(?:\.[\w-]*){0,4}"),
    )
]
_HEADER = re.compile(
    r"(?i)\b((?:proxy-)?authorization|x-[a-z-]*(?:key|token|auth|secret)|(?:set-)?cookie(?=[^\r\n]*=))"
    r"(\\*[\"']?[ \t]*[:=][ \t]*\\*[\"']?)((?:[^\r\n\"'\\]|(?<==)\"[^\"\r\n]*\")+)"
)
_BEARER = re.compile(r"(?i)\b(bearer|basic)[ \t]+(?=\S*[\d=._~+/]|\S{20})([A-Za-z0-9+/_.~=-]{8,})")
_AT = r"[A-Za-z][A-Za-z0-9+.-]{0,30}://"  # bornes : coût linéaire même sur une entrée hostile
_USERINFO = re.compile(rf"({_AT})([^\s/?#\"'<>]*)@")
_PARAM = re.compile(r"([?&;#])([\w.%-]+)=([^&;#\s\"'<>]+)")
_FRAGMENT = re.compile(rf"({_AT}[^\s\"'<>#]{{0,2000}})#([^\s\"'<>]+)")
_ENTROPIC = re.compile(r"(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{12,}\Z")
_LEFT = rf"(?i)(?<![\w.-])({_NAME})(\\*[\"']?\]?\s*(?:=>|=|:)\s*(?:[rbuf]{{1,2}}(?=[\"']))?)"
# Une ligne qui affecte elle-même une valeur sensible ferme d'office un guillemet resté ouvert.
_QUOTED = re.compile(
    _LEFT + rf"(\\*[\"'])((?:\\.|(?!\3|\n[^\n]*(?:{_NAME})[\"'\\]*\s*[:=]).){{0,4000}}?)(\3)", re.S
)
_UNCLOSED = re.compile(_LEFT + r"(\\*[\"'])([^\r\n]*)")
_ASSIGNED = re.compile(
    rf"(?i)(?<![\w.-])({_NAME})(\\*[\"']?[ \t]*(?:=>|=|:)[ \t]*)(?![\"'\\\s]|//)([^\s,;&\"'}}\])]+)"
)
_FLAG = re.compile(rf"(?i)(?<!\S)(--?(?:[a-z0-9-]*-)?(?:{_WORD}))([ \t]+)(?!-)([\"']?)([^\s\"']+)\3")
_KEY_BLOCK = rf"([ \t]*)((?:- )?[\"']?(?:{_NAME})[\"']?[ \t]*:[ \t]*[|>][+-]?\d?[ \t]*\r?\n)"
_BLOCK = re.compile(rf"(?im)^{_KEY_BLOCK}((?:\1[ \t]+\S[^\r\n]*(?:\r?\n|\Z)|[ \t]*\r?\n)+)")
_BLOCK_OPEN = re.compile(rf"(?i){_KEY_BLOCK}\Z")
_PERCENT = re.compile(r"[\w.~:/?#@!$&()*+,;=%-]{6,}")
_WRAPPED_LINE = re.compile(r"\s*[A-Za-z0-9+/]{60,}\s*\Z")
_WRAPPED = re.compile(r"(?m)^(?:[A-Za-z0-9+/]{60,}\r?\n)+[A-Za-z0-9+/]*={0,2}")
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{16,}={0,2}(?![A-Za-z0-9+/_=-])")
_HEX = re.compile(r"(?<![0-9A-Za-z])(?:[0-9a-fA-F]{2}){12,}(?![0-9A-Za-z])")


def mask(kind):
    return f"[REDACTED:{kind}]"


def sensitive_name(name):
    return bool(_FULL.match(name))


def _assigned(match):
    quoted = match.re is not _ASSIGNED
    name, value = match[1], match[4] if quoted else match[3]
    if not value or _PLAIN.match(value) or (_SHORT.search(name) and len(value) < 8):
        return match[0]
    if not quoted and (
        _CODE.match(value) or (re.search("(?i)token", name) and re.fullmatch(r"\d{1,6}", value))
    ):
        return match[0]
    if not quoted:
        return f"{name}{match[2]}{mask('value')}"
    return f"{name}{match[2]}{match[3]}{mask('value')}{match[5] if match.re is _QUOTED else ''}"


def _userinfo(match):
    scheme, user = match[1], match[2]
    # Un utilisateur SSH seul est une identité, pas un secret.
    if not user or (scheme.lower() in ("ssh://", "git+ssh://", "sftp://") and ":" not in user):
        return match[0]
    return f"{scheme}{mask('url-userinfo')}@"


def _param(match):
    return f"{match[1]}{match[2]}={mask('url-param')}" if sensitive_name(unquote(match[2])) else match[0]


def _fragment(match):
    return f"{match[1]}#{mask('url-fragment')}" if _ENTROPIC.match(match[2]) else match[0]


def _header(match):
    return match[0] if _PLAIN.match(match[3].strip()) else f"{match[1]}{match[2]}{mask('header')}"


def _hides_secret(text):
    return _rules(text) != text


def _percent(match):
    plain = match[0]
    if "%" not in plain:
        return plain
    for _ in range(3):  # double ou triple encodage
        plain = unquote(plain)
        if _hides_secret(plain):
            return mask("encoded")
    return match[0]


def _decoded(match):
    raw = "".join(match[0].split())
    try:
        if match.re is _HEX:
            data = bytes.fromhex(raw)
        else:
            body = raw.rstrip("=").replace("-", "+").replace("_", "/")
            data = base64.b64decode(
                body[: len(body) - (len(body) % 4 == 1)] + "=" * (-len(body) % 4), validate=True
            )
        text = data.decode("utf-8")
    except (binascii.Error, ValueError):
        return match[0]
    return mask("encoded") if _hides_secret(text) else match[0]


def _rules(text):
    text = _PEM.sub(mask("private-key"), text)
    for rule, action in (
        (_USERINFO, _userinfo),
        (_PARAM, _param),
        (_FRAGMENT, _fragment),
        (_HEADER, _header),
    ):
        if rule is not _FRAGMENT or "#" in text:
            text = rule.sub(action, text)
    text = _BEARER.sub(lambda m: f"{m[1]} {mask('bearer')}", text)
    for kind, rule in _SHAPES:
        text = rule.sub(mask(kind), text)
    text = _BLOCK.sub(lambda m: f"{m[1]}{m[2]}{m[1]}  {mask('value')}\n", text)
    text = _UNCLOSED.sub(_assigned, _QUOTED.sub(_assigned, text))
    text = _FLAG.sub(lambda m: m[0] if _PLAIN.match(m[4]) else f"{m[1]}{m[2]}{mask('value')}", text)
    return _ASSIGNED.sub(_assigned, text)


def variants(secret):
    """Formes sous lesquelles une valeur connue peut réapparaître."""
    raw = secret.encode()
    found = {
        secret,
        quote(secret, safe=""),
        quote(secret),
        raw.hex(),
        raw.hex().upper(),
        json.dumps(secret)[1:-1],
        json.dumps(secret, ensure_ascii=False)[1:-1],
    }
    for shift in range(3):  # les trois alignements possibles dans un bloc base64 plus long
        coded = base64.b64encode(b"\0" * shift + raw).decode()
        # Retirer les caractères qui mêlent des bits voisins au début et à la fin.
        coded = coded[(0, 2, 3)[shift] : len(coded) - (0, 3, 2)[(len(raw) + shift) % 3]]
        found |= {coded, coded.replace("+", "-").replace("/", "_")}
    if "\n" in secret:
        found |= {line.strip() for line in secret.splitlines() if len(line.strip()) >= 8}
    return sorted((x for x in found if len(x) >= 4), key=len, reverse=True)


def redact(text, known=()):
    """Texte sans secret reconnu. known : valeurs exactes à retirer sous toutes leurs formes."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "replace")
    text = _INVISIBLE.sub("", str(text))
    for secret in known:
        for form in variants(secret):
            text = text.replace(form, mask("known"))
    text = _PERCENT.sub(_percent, _rules(text))
    for rule in (_WRAPPED, _BASE64, _HEX):
        text = rule.sub(_decoded, text)
    return text


_GIT_START = re.compile(
    rf"(?:(?<![\w+.-])[A-Za-z0-9+.-]{{2,20}}::)?{_AT}|(?<![\w:/.])//(?=[^\s/]*@)|"
    r"(?<![\w+./-])[a-z0-9+.-]{2,12}::(?=\S*[@?#])|(?<![\w./-])ext::"
)


def redact_url(url):
    """URL affichable : ni utilisateur HTTP, ni requête, ni fragment."""
    match = re.match(rf"((?:[A-Za-z0-9+.-]+::)?(?:{_AT}|//))(.*)\Z", url, re.S)
    if not match:  # chemin local, forme scp, ou assistant distant dont l'adresse est libre
        return (
            url.split("::", 1)[0] + "::" + mask("url") if re.match(r"[A-Za-z0-9+.-]+::", url) else redact(url)
        )
    head, rest = match[1], match[2]
    base, *tail = re.split(r"(?=[?#])", rest, maxsplit=1)
    if tail and "@" in tail[0]:
        return head + mask("url")  # frontière ambiguë entre utilisateur et requête
    if "@" in base:
        user, host = base.rsplit("@", 1)
        ssh = "ssh://" in head.lower() and re.fullmatch(r"[\w.-]+", user)
        base = (user if ssh else mask("url-userinfo")) + "@" + host
    return redact(head + base) + (tail[0][0] + mask("url-query") if tail else "")


def redact_git(text, known=()):
    """Sortie ou erreur de Git : chaque URL citée passe par redact_url, puis règles générales."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "replace")
    text = _INVISIBLE.sub("", str(text))
    out, position = [], 0
    while match := _GIT_START.search(text, position):
        quoted = text[match.start() - 1 : match.start()]
        # Entre guillemets, l'URL court jusqu'au guillemet fermant suivi d'une ponctuation ou d'un blanc.
        rule = re.escape(quoted) + r"(?=[\s:,.;)\]]|\Z)|[\r\n]" if quoted in ("'", '"') else r"[\s\"'<>)]"
        end = re.compile(rule).search(text, match.end())
        stop = end.start() if end else len(text)
        out += [text[position : match.start()], redact_url(text[match.start() : stop])]
        position = stop
    return redact("".join(out) + text[position:], known)


def redact_obj(value, known=(), _depth=0):
    """Copie masquée d'une structure JSON. Une clé sensible masque toute sa valeur."""
    if _depth > DEPTH:
        return mask("depth")
    if isinstance(value, dict):
        # Forme {"name": "DB_PASSWORD", "value": …} : attributs OpenTelemetry, variables Docker.
        label = value.get("key", value.get("name"))
        named = isinstance(label, str) and sensitive_name(label)
        return {
            redact(str(k), known): _hide(v)
            if sensitive_name(str(k)) or (named and k == "value")
            else redact_obj(v, known, _depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact_obj(x, known, _depth + 1) for x in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(value, known)


def _hide(value):
    plain = (
        value is None
        or isinstance(value, bool)
        or not value
        or (isinstance(value, str) and _PLAIN.match(value))
    )
    return value if plain else mask("value")


def redact_exception(error, known=()):
    """Types et messages masqués de toute la chaîne d'exceptions, sans pile ni valeurs locales."""
    seen, lines, queue = set(), [], [error]
    while queue:
        item = queue.pop(0)
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        texts = [
            item,
            *(getattr(item, x, None) for x in ("stderr", "stdout")),
            *getattr(item, "__notes__", ()),
        ]
        lines.append(f"{type(item).__name__}: " + " | ".join(redact_git(x, known) for x in texts if x))
        queue += [*getattr(item, "exceptions", ()), item.__cause__, item.__context__]
    return "\n".join(lines)


class RedactingFormatter(logging.Formatter):
    """Masque message, arguments et exceptions d'un journal avant leur écriture."""

    known = ()

    def format(self, record):
        return redact_git(super().format(record), self.known)


class StreamRedactor:
    """Masque un flux reçu par fragments : un secret coupé en deux n'est jamais émis à moitié."""

    def __init__(self, known=(), strict=False, limit=LIMIT):
        self.known, self.limit = tuple(known), limit
        self.rule = redact_git if strict else redact
        self.pending, self.dropped = "", False

    def _open(self, text):
        """Vrai si une construction multiligne reste ouverte à la fin du texte."""
        if any(not _PEM_END.search(text, m.end()) for m in _PEM_OPEN.finditer(text)):
            return True
        lines = text.splitlines(keepends=True)
        if _WRAPPED_LINE.match(lines[-1]):
            return True
        for line in reversed(lines):
            if _BLOCK_OPEN.match(line):
                return True
            if line.strip() and line[0] not in " \t":
                break
        if _UNCLOSED.search(_QUOTED.sub("", "".join(lines[-HELD_LINES:]))):
            return True
        return any(
            text.endswith(secret[:n])
            for secret in self.known
            for n in range(secret.find("\n") + 1, len(secret))
            if "\n" in secret
        )

    def feed(self, chunk):
        if self.dropped:
            return ""
        self.pending += chunk
        cut = self.pending.rfind("\n") + 1
        ready = self.pending[:cut]
        if ready and not self._open(ready):
            self.pending = self.pending[cut:]
            return self.rule(ready, self.known)
        if len(self.pending) > self.limit:
            self.pending, self.dropped = "", True
            return mask("overflow") + "\n"
        return ""

    def close(self):
        rest, self.pending = self.pending, ""
        return self.rule(rest, self.known)


def run(args, *, cwd=None, env=None, timeout=120, known=()):
    """Lance une commande sans shell. Rend (code, stdout, stderr) masqués, jamais les octets d'origine."""
    exe = shutil.which(args[0])
    if not exe:
        return 127, "", f"{args[0]} introuvable"
    try:
        done = subprocess.run(  # noqa: S603 - sans shell
            [exe, *args[1:]],
            cwd=cwd,
            env=env,
            timeout=timeout,
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return 124, "", "délai dépassé"
    return done.returncode, redact_git(done.stdout, known), redact_git(done.stderr, known)


def main():
    """Filtre stdin vers stdout."""
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8", errors="replace")
    redactor = StreamRedactor(strict=True)
    for line in sys.stdin:
        sys.stdout.write(redactor.feed(line))
    sys.stdout.write(redactor.close())
    return 0


if __name__ == "__main__":
    sys.exit(main())
