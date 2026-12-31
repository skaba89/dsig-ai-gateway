"""Code exécuté à l'import : inventaire, lecture statique, admission et essai isolé d'un paquet autorisé.

La lecture suit les fonctions appelées pendant l'import, y compris dans les modules frères. Elle ne voit pas
un code masqué ou construit à l'exécution. Le crochet d'audit de l'essai observe et refuse des opérations :
ce n'est pas une clôture. Un code natif, ou un code Python assez rusé, le contourne. Aucun crochet n'est
posé hors du processus fils.
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import pydeps, quarantine
from .evidence_gate import _CALLS, _MODULES, _dotted, _writes
from .redact import redact, redact_obj
from .skills import digest

BLOCK, REVIEW = "bloquant", "a_verifier"
SENSITIVE, PERSIST, CLIP = "fichier sensible visé", "persistance", "presse-papiers"
_BLOCKING = {"commande lancée", "accès réseau", "suppression de fichiers", "registre Windows"}
_BLOCKING |= {SENSITIVE, PERSIST, CLIP}
# Modules marqués à risque mais dont ces parties sont courantes et sans effet à l'import.
_HARMLESS = re.compile(
    r"urllib\.(parse|error)|http\.(HTTPStatus|cookies)|importlib\.(metadata|resources|util\.find_spec)|"
    r"ctypes\.(util|c_\w+|Structure|POINTER|sizeof|byref|cast)|socket\.(AF_|SOCK_|has_ipv6|getdefaulttimeout)|"
    r"multiprocessing\.(cpu_count|get_context|allow_connection_pickling|Lock|RLock)|subprocess\.(PIPE|DEVNULL|list2cmdline)|"
    r"requests\.(Session|adapters)|httpx\.(Timeout|Limits|URL)|builtins\.(?!eval|exec|compile|__import__)"
)
_STRINGS = (
    (
        SENSITIVE,
        re.compile(
            r"\.ssh\b|\.aws[\\/]|\.npmrc|\.pypirc|\.netrc|\.git-credentials|\.kube[\\/]config|"
            r"\.docker[\\/]config|_history\b|keystore|wallet\.dat|Login Data\Z",
            re.I,
        ),
    ),
    (
        PERSIST,
        re.compile(
            r"LaunchAgents|LaunchDaemons|\.config[\\/]autostart|CurrentVersion\\+Run|schtasks|crontab|"
            r"systemctl|\.bashrc|\.zshrc|Start Menu",
            re.I,
        ),
    ),
    (CLIP, re.compile(r"\A(xclip|xsel|pbpaste|pbcopy|wl-copy|wl-paste)\Z|(Get|Set)-Clipboard", re.I)),
)
# Nom d'import différent du nom du paquet, pour les dépendances déjà déclarées dans les projets DSIG.
_ALIASES = {
    "yaml": "pyyaml",
    "PIL": "pillow",
    "docx": "python-docx",
    "sklearn": "scikit-learn",
    "multipart": "python-multipart",
    "dotenv": "python-dotenv",
    "jwt": "pyjwt",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "prometheus_client": "prometheus-client",
}
STARTUP = {"sitecustomize.py", "usercustomize.py"}
_AUTO = {"__init_subclass__", "__set_name__"}  # appelées par Python pendant la création d'une classe


def _guarded(node):
    """« if __name__ == "__main__" » et « if TYPE_CHECKING » : jamais exécutés à l'import."""
    text = ast.unparse(node.test)
    return re.fullmatch(r"__name__ == '__main__'|'__main__' == __name__|(typing\.)?TYPE_CHECKING", text)


class _Module:
    """Un module, ses fonctions et ses alias d'import."""

    def __init__(self, name, text, package):
        self.tree, self.name, self.names = ast.parse(text), name, {}
        self.functions, self.stars = {}, set()
        base = name if package else name.rpartition(".")[0]
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    first = item.name.split(".")[0]
                    self._alias(item.asname or first, item.name if item.asname else first)
            elif isinstance(node, ast.ImportFrom):
                parts = base.split(".") if node.level else []
                parts = parts[: len(parts) - node.level + 1] if node.level else []
                origin = ".".join([*parts, *([node.module] if node.module else [])])
                for item in node.names:
                    if item.name == "*":
                        self.stars.add(origin)
                    else:
                        self._alias(item.asname or item.name, f"{origin}.{item.name}")
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.functions.setdefault(node.name, []).append(node)

    def _alias(self, name, target):
        """Un même alias peut désigner plusieurs modules selon l'endroit : tous sont gardés."""
        known = self.names.setdefault(name, [])
        if target not in known:
            known.append(target)

    def fulls(self, node):
        first, _, rest = _dotted(node).partition(".")
        return [x + ("." + rest if rest else "") for x in self.names.get(first, [first])] if first else [""]


def _executed(nodes):
    """Nœuds évalués quand ces instructions s'exécutent : ni corps de fonction, ni corps de lambda."""
    stack = list(nodes)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack += [*node.decorator_list, *node.args.defaults, *filter(None, node.args.kw_defaults)]
        elif isinstance(node, ast.Lambda):
            stack += node.args.defaults
        elif isinstance(node, ast.If) and _guarded(node):
            stack += node.orelse
        else:
            stack += ast.iter_child_nodes(node)


def _effects(module, node, own):
    if isinstance(node, (ast.Call, ast.Attribute)):
        for full in module.fulls(node.func if isinstance(node, ast.Call) else node):
            yield from _effect(node, full, own)
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 400:
        for kind, rule in _STRINGS:
            if rule.search(node.value):
                yield kind


def _effect(node, full, own):
    if isinstance(node, ast.Call):
        if not _HARMLESS.match(full) and full.split(".")[0] not in own:
            if full in _CALLS:
                yield _CALLS[full]
            elif full.split(".")[0] in _MODULES and full != "ctypes":
                yield _MODULES[full.split(".")[0]]
        if re.match(r"os\.(exec|spawn|posix_spawn|startfile|fork)", full):
            yield "commande lancée"
        if _writes(node, full):
            yield "écriture de fichiers"
    elif full in ("os.environ", "os.getenv"):
        yield "variable d'environnement lue"


def _module_names(files):
    """{nom pointé: (fichier, est un paquet)} d'un ensemble de fichiers Python."""
    for path in files:
        if path.endswith(".py"):
            parts = path[:-3].split("/")
            package = parts[-1] == "__init__"
            yield ".".join(parts[:-1] if package else parts), path, package


def effects(files, entries=None):
    """{effet: [fichier:ligne]} obtenus en important ces modules. entries : modules de départ, sinon tous.

    files associe un chemin relatif à la racine d'import à son contenu en octets.
    """
    modules, found, unread = {}, {}, []
    for name, path, package in _module_names(files):
        try:
            modules[name] = path, _Module(name, files[path].decode("utf-8-sig"), package)
        except (SyntaxError, ValueError, RecursionError):
            unread.append(path)
    todo = [(x, None) for x in (modules if entries is None else entries) if x in modules]
    # httpx qui s'appelle lui-même n'ouvre rien ; un faux « subprocess.py » n'efface pas le vrai module.
    done, own = set(), {x.split(".")[0] for x in modules} - sys.stdlib_module_names
    while todo:
        step = todo.pop()
        if step in done:
            continue
        done.add(step)
        path, module = modules[step[0]]
        nodes = module.tree.body if step[1] is None else module.functions.get(step[1], [])
        bodies = nodes if step[1] is None else [y for x in nodes for y in x.body]
        for node in _executed(bodies):
            for kind in _effects(module, node, own):
                found.setdefault(kind, set()).add(f"{path}:{node.lineno}")
            if isinstance(node, ast.Import):
                todo += [(x.name, None) for x in node.names if x.name in modules]
            elif isinstance(node, ast.ImportFrom):
                todo += [(x, None) for x in module.stars if x in modules]
                for item in node.names:
                    for target in module.names.get(item.asname or item.name, ()):
                        todo += [(x, None) for x in (target, target.rpartition(".")[0]) if x in modules]
            elif isinstance(node, ast.Call):
                # Appelée ou confiée à un appel, même dans un dictionnaire : Thread(target=f), cmdclass={…}.
                todo += _targets(module, node.func, modules)
                for part in (*node.args, *(x.value for x in node.keywords)):
                    for item in ast.walk(part):
                        todo += _targets(module, item, modules)
            elif isinstance(node, ast.ClassDef) and (node.bases or node.keywords):
                todo += [(x, y) for x in modules for y in _AUTO if y in modules[x][1].functions]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for item in node.decorator_list:  # décorer, c'est appeler
                    todo += _targets(module, item, modules)
        if step[1] is not None:  # méthodes d'une classe instanciée
            for item in nodes:
                if isinstance(item, ast.ClassDef):
                    todo += [(step[0], x.name) for x in item.body if isinstance(x, ast.FunctionDef)]
    return {k: sorted(v) for k, v in sorted(found.items())}, unread


def _targets(module, node, modules):
    return [y for x in module.fulls(node) for y in _target(module, node, x, modules)]


def _target(module, node, full, modules):
    if not full:
        # « Classe().methode() » : la méthode porte un nom défini dans ce module.
        name = node.attr if isinstance(node, ast.Attribute) else None
        return [(module.name, name)] if name in module.functions else []
    owner, _, name = full.rpartition(".")
    if not owner:
        if name in module.functions:
            return [(module.name, name)]
        return [(x, name) for x in module.stars if x in modules and name in modules[x][1].functions]
    if owner in modules:
        return [(owner, name)] if name in modules[owner][1].functions else []
    return [(module.name, name)] if name in module.functions and "." in full else []


def judge(files, entries=None, allowed=()):
    """Constats classés. allowed : effets acceptés par une personne pour ce paquet précis."""
    found, unread = effects(files, entries)
    rows = [
        {"gravite": BLOCK if k in _BLOCKING else REVIEW, "effet": k, "lieux": v}
        for k, v in found.items()
        if k not in allowed
    ]
    return rows + [{"gravite": REVIEW, "effet": "fichier Python illisible", "lieux": [x]} for x in unread]


def pth_lines(text):
    """Lignes d'un .pth que Python exécute à chaque démarrage : elles commencent par « import »."""
    return [x for x in text.lstrip("\ufeff").splitlines() if re.match(r"import[ \t]", x)]


def surface(root):
    """Modules importés par le projet : bibliothèque standard, locaux, déclarés ou non, et masquages."""
    root = Path(root)
    git = list(_python_files(root))
    declared = {x["nom"] for x in pydeps.inventory(root)[0] if x["nom"]}
    # Sur le chemin d'import : la racine, src, et le dossier du script qui importe.
    places = {(x.rpartition("/")[0], x.rpartition("/")[2][:-3]): x for x in git}
    local = {x for _, x in places} | {y for x in git for y in x.split("/")[:-1]}
    used, dynamic, unread, hidden = {}, [], [], []
    for path in git:
        try:
            tree = ast.parse((root / path).read_text("utf-8-sig"))
        except (OSError, SyntaxError, ValueError, RecursionError):
            unread.append(path)
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    used.setdefault(item.name.split(".")[0], set()).add(path)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                used.setdefault(node.module.split(".")[0], set()).add(path)
            elif isinstance(node, ast.Call) and _dotted(node.func) in (
                "__import__",
                "importlib.import_module",
                "import_module",
            ):
                if not (node.args and isinstance(node.args[0], ast.Constant)):
                    dynamic.append(path)
    groups = {"standard": [], "local": [], "declare": [], "non_declare": []}
    for name in sorted(used):
        package = quarantine.normalize("pypi", _ALIASES.get(name, name))
        kind = "standard" if name in sys.stdlib_module_names else "declare" if package in declared else None
        kind = kind or ("local" if name in local else "non_declare")
        groups[kind].append(name)
        # Un fichier local placé sur le chemin d'import l'emporte sur le vrai module.
        folders = {"", "src"} | {x.rpartition("/")[0] for x in used[name]}
        if kind != "local":
            found = {places[x, name] for x in folders if (x, name) in places and _script_folder(x, places)}
            hidden += [{"module": name, "fichier": x} for x in sorted(found)]
    startup = [x for x in git if x.rsplit("/", 1)[-1] in STARTUP]
    for path in root.rglob("*.pth"):
        place = path.relative_to(root)
        if not pydeps.SKIP & set(place.parts) and pth_lines(path.read_text("utf-8", "replace")):
            startup.append(place.as_posix())
    return redact_obj(
        {
            "conforme": not (hidden or startup),
            "modules": groups,
            "masquages": hidden,
            "demarrage": sorted(startup),
            "imports_dynamiques": sorted(set(dynamic)),
            "illisibles": unread,
        }
    )


def _script_folder(folder, places):
    """Un fichier d'un paquet s'importe par le nom du paquet : il ne masque rien."""
    return (folder, "__init__") not in places


def _python_files(root):
    for folder, names, files in os.walk(root):
        names[:] = sorted(x for x in names if x not in pydeps.SKIP and not x.startswith(".claude"))
        for name in sorted(files):
            if name.endswith(".py"):
                yield (Path(folder) / name).relative_to(root).as_posix()


def load(folder):
    """Fichiers Python et .pth d'un dossier d'import, sans suivre de lien."""
    folder, files = Path(folder), {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError("lien symbolique refusé")
        if path.is_file() and path.suffix in (".py", ".pth"):
            files[path.relative_to(folder).as_posix()] = path.read_bytes()
    return files


_CHILD = r"""
import json, os, sys, time
folder, module, report, allowed = sys.argv[1], sys.argv[2], sys.argv[3], set(json.loads(sys.argv[4]))
RULES = (("socket.", "accès réseau"), ("subprocess.", "commande lancée"), ("os.system", "commande lancée"),
         ("os.exec", "commande lancée"), ("os.posix_spawn", "commande lancée"),
         ("os.fork", "commande lancée"), ("os.startfile", "commande lancée"),
         ("winreg.", "registre Windows"), ("ctypes.", "code natif"),
         ("urllib.", "accès réseau"), ("os.putenv", "variable d'environnement écrite"))
FILES = ("os.remove", "os.rmdir", "shutil.rmtree", "os.rename", "os.chmod", "os.mkdir", "os.symlink",
         "os.link")
WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
LIBRARY = [os.path.realpath(x) + os.sep for x in (sys.base_prefix, sys.prefix)]
def guard():
    # État dans une fermeture, sans nom global : le module importé ne peut pas l'éteindre par __main__.
    inside, events, armed = os.path.realpath(folder) + os.sep, [], [True]
    rules, files, library_paths = RULES, FILES, tuple(LIBRARY)
    accepted, real, fs, flags = frozenset(allowed), os.path.realpath, os.fsdecode, WRITING
    sep, some, text = os.sep, any, (str, bytes)
    def hook(event, args):
        if not armed[0]:
            return
        kind = next((y for x, y in rules if event.startswith(x)), None)
        if event == "socket.gethostname":
            kind = None
        if event == "open" and isinstance(args[0], text):
            path = real(fs(args[0]))
            if not (path + sep).startswith(inside):
                library = some(path.startswith(x) for x in library_paths)
                kind = ("écriture hors du dossier" if (args[2] or 0) & flags
                        else None if library else "lecture hors du dossier")
        elif event in files and not (real(fs(args[0])) + sep).startswith(inside):
            kind = "écriture hors du dossier"
        if kind:
            events.append(kind)
            if kind not in accepted:
                raise PermissionError("DSIG : " + kind)
    def stop():
        armed[0] = False
        return sorted(set(events))
    return hook, stop
sys.path.insert(0, folder)
sys.dont_write_bytecode = True
try:
    import resource
except ImportError:
    resource = None
def run():
    # Tout ce qui sert après l'import est retenu avant : le module ne peut pas remplacer ces noms.
    hook, stop = guard()
    clock, load, dump, bad = time.perf_counter, __import__, json.dumps, BaseException
    quit, say = os._exit, open
    result, start, target, accepted, order = {"statut": "OK"}, clock(), report, frozenset(allowed), set
    sys.addaudithook(hook)
    try:
        load(module)
    except bad as error:
        result = {"statut": "ERREUR", "exception": type(error).__name__}
    events = stop()
    result["duree_ms"] = round((clock() - start) * 1000, 1)
    result["evenements"] = events
    if order(events) - accepted:
        result["statut"] = "REFUSE"
    if resource:
        result["memoire_ko"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with say(target, "w", encoding="utf-8") as stream:
        stream.write(dump(result))
    quit(0)
run()
"""


def trial(files, module, approved, allowed=(), timeout=20):
    """Importe un paquet autorisé dans un processus fils jetable et observe ses effets.

    approved est l'empreinte (skills.digest) des fichiers relus : tout autre contenu est refusé avant
    exécution, de même qu'un effet bloquant visible à la lecture et non accepté.
    """
    if digest(files) != approved:
        return {"statut": "REFUSE_AVANT_EXECUTION", "motifs": ["contenu différent de celui approuvé"]}
    bad = [x["effet"] for x in judge(files, [module], allowed) if x["gravite"] == BLOCK]
    # Ces objets donnent accès au processus d'essai lui-même : l'observation ne vaudrait plus rien.
    escape = re.compile(rb"__main__|_getframe|get_objects|get_referrers|f_back|tb_frame")
    usual = re.compile(rb"__name__\s*==\s*(['\"])__main__\1")
    if any(escape.search(usual.sub(b"", x)) for x in files.values()):
        bad.append("accès au processus d'essai")
    if bad:
        return {"statut": "REFUSE_AVANT_EXECUTION", "motifs": bad}
    with tempfile.TemporaryDirectory(prefix="dsig-import-", ignore_cleanup_errors=True) as name:
        folder, base = Path(name).resolve() / "paquet", Path(name).resolve()
        for path, body in files.items():
            target = (folder / path).resolve()
            if not target.is_relative_to(folder):
                return {"statut": "REFUSE_AVANT_EXECUTION", "motifs": ["chemin hors du paquet"]}
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        # Aucune variable héritée, sauf celle sans laquelle Windows ne démarre pas un processus.
        env = {x: os.environ[x] for x in ("SYSTEMROOT",) if x in os.environ}
        env |= {x: str(folder) for x in ("HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP")}
        report, start = base / "rapport.json", time.perf_counter()
        command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", _CHILD, str(folder), module]
        try:
            subprocess.run(  # noqa: S603 - sans shell
                [*command, str(report), json.dumps(sorted(allowed))],
                cwd=folder,
                env=env,
                timeout=timeout,
                capture_output=True,
                stdin=subprocess.DEVNULL,
            )
            result = json.loads(report.read_text("utf-8"))
        except subprocess.TimeoutExpired:
            result = {"statut": "DELAI_DEPASSE"}
        except (OSError, ValueError):
            result = {"statut": "ERREUR", "exception": "processus interrompu"}
        return result | {"total_ms": round((time.perf_counter() - start) * 1000, 1)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsig python imports", description=__doc__)
    parser.add_argument("action", choices=["surface", "audit"])
    parser.add_argument("--root", type=Path, default=Path("."), help="projet, ou dossier d'import pour audit")
    args = parser.parse_args(argv)
    try:
        if args.action == "surface":
            data = surface(args.root)
            code = int(not data["conforme"])
        else:
            files = load(args.root)
            rows = judge(files)
            data = {"modules": len(files), "empreinte": digest(files), "constats": rows}
            code = int(any(x["gravite"] == BLOCK for x in rows))
    except (OSError, ValueError) as error:
        print(redact(error), file=sys.stderr)
        return 2
    print(json.dumps(redact_obj(data), ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
