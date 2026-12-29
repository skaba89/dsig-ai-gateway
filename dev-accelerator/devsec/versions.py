"""Comparaison de versions : PEP 440 (dont calendaires), SemVer, plages d'avis de sécurité."""

import re
from datetime import date

_PEP = re.compile(
    r"v?(?:(\d+)!)?(\d+(?:\.\d+)*)(?:[-_.]?(a|b|c|rc|alpha|beta|pre|preview)[-_.]?(\d*))?"
    r"(?:-(\d+)|[-_.]?(post|rev|r)[-_.]?(\d*))?(?:[-_.]?(dev)[-_.]?(\d*))?"
    r"(?:\+([a-z0-9]+(?:[-_.][a-z0-9]+)*))?\Z",
    re.I,
)
_SEM = re.compile(
    r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z.-]+)?\Z"
)
_PRE = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 2, "rc": 2, "pre": 2, "preview": 2}
_CLAUSE = re.compile(r"\s*(===|~=|==|!=|<=|>=|<|>|=)?\s*([^\s,<>=!~]+)\s*\Z")


class InvalidVersion(ValueError):
    """Version ou plage illisible : jamais assimilée à une version saine."""


def key(version, scheme="pep440"):
    """Clé de tri. scheme : pep440 (PyPI, calendaires comprises) ou semver (npm)."""
    text = str(version).strip()
    if scheme == "semver":
        match = _SEM.match(text)
        if not match:
            raise InvalidVersion("version SemVer invalide")
        parts = tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in (match[4] or "").split(".") if x)
        return tuple(int(match[i]) for i in (1, 2, 3)), (0, parts) if parts else (1, ())
    if scheme != "pep440":
        raise InvalidVersion("schéma inconnu")
    match = _PEP.match(text)
    if not match:
        raise InvalidVersion("version PEP 440 invalide")
    epoch, release, pre, pre_n, post_n, post, post_m, dev, dev_n, local = match.groups()
    numbers = [int(x) for x in release.split(".")]
    while len(numbers) > 1 and not numbers[-1]:
        numbers.pop()
    is_post = post_n is not None or post is not None
    post_key = int(post_n or post_m or 0) if is_post else -1
    if pre:
        pre_key = (_PRE[pre.lower()], int(pre_n or 0))
    else:  # une version dev seule précède ses préversions, une version finale les suit
        pre_key = (-1, 0) if dev and not is_post else (9, 0)
    local_key = (
        tuple((1, int(x), "") if x.isdigit() else (0, 0, x.lower()) for x in re.split(r"[-_.]", local))
        if local
        else ()
    )
    return (
        int(epoch or 0),
        tuple(numbers),
        pre_key,
        post_key,
        int(dev_n or 0) if dev else float("inf"),
        local_key,
    )


def compare(left, right, scheme="pep440"):
    one, two = key(left, scheme), key(right, scheme)
    return (one > two) - (one < two)


def is_prerelease(version, scheme="pep440"):
    found = key(version, scheme)
    return found[1][0] == 0 if scheme == "semver" else found[2][0] < 9 or found[4] != float("inf")


def calendar(version):
    """Date d'une version AAAA.M.J, sinon None."""
    match = re.match(r"(20\d\d)\.(\d{1,2})\.(\d{1,2})(?!\d)", str(version))
    try:
        return date(*map(int, match.groups())) if match else None
    except ValueError:
        return None


def _prefix(version, pattern):
    wanted = [int(x) for x in pattern[:-2].split(".")]
    have = list(key(version)[1])
    return (have + [0] * len(wanted))[: len(wanted)] == wanted


def _clause(version, clause, scheme):
    match = _CLAUSE.match(clause)
    if not match:
        raise InvalidVersion("plage illisible")
    operator, bound = match[1] or "==", match[2]
    if bound.endswith(".*"):
        if operator not in ("==", "!=") or scheme != "pep440" or not re.fullmatch(r"\d+(\.\d+)*\.\*", bound):
            raise InvalidVersion("plage illisible")
        return _prefix(version, bound) == (operator == "==")
    if operator == "~=":
        parts = re.match(r"\d+(?:\.\d+)+", bound)
        if not parts or scheme != "pep440":
            raise InvalidVersion("plage illisible")
        return compare(version, bound) >= 0 and _prefix(version, parts[0].rsplit(".", 1)[0] + ".*")
    order = compare(version, bound, scheme)
    return {
        "==": order == 0,
        "===": order == 0,
        "=": order == 0,
        "!=": order != 0,
        "<=": order <= 0,
        ">=": order >= 0,
        "<": order < 0,
        ">": order > 0,
    }[operator]


def in_range(version, spec, scheme="pep440"):
    """Vrai si la version satisfait « >= 1, < 2 || 3.0 ». Une plage vide couvre tout."""
    if not spec or not spec.strip():
        key(version, scheme)
        return True
    # Évaluer toutes les clauses : une plage illisible lève toujours une erreur.
    return any([all([_clause(version, c, scheme) for c in group.split(",")]) for group in spec.split("||")])
