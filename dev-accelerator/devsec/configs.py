"""Découverte en lecture seule des serveurs MCP déclarés pour Claude Code, Codex et Cursor.

Emplacements documentés au 28 décembre 2026 : code.claude.com/docs/en/mcp et managed-mcp,
learn.chatgpt.com/docs/config-file/config-reference (cible de developers.openai.com/codex),
docs.grok.com/build/agents-window/mcp (cible de cursor.com/docs/context/mcp).
Aucune valeur d'environnement, d'en-tête ou d'URL ne quitte ce module sans masquage.
"""

import json
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

try:
    import tomllib
except ImportError:  # Python 3.10 : la configuration Codex est alors signalée illisible, jamais ignorée
    tomllib = None

LOOPBACK = ("localhost", "127.0.0.1", "::1")
_VALUED = {
    "uvx": {
        "--python",
        "-p",
        "--with",
        "--index-url",
        "-i",
        "--index",
        "--extra-index-url",
        "--with-requirements",
    },
    "npx": {"--registry", "-c", "--call", "--node-options"},
    "pipx": {"--python", "--index-url", "--pip-args"},
}


@dataclass
class Server:
    agent: str
    scope: str
    name: str
    transport: str
    source: str
    ecosystem: str | None = None
    package: str | None = None
    version: str | None = None
    command: str | None = None
    host: str | None = None
    env_names: list = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)  # interne : jamais dans un rapport

    def public(self):
        from .redact import redact_obj

        return redact_obj({k: v for k, v in vars(self).items() if k not in ("raw", "env_names")}) | {
            "env_names": sorted(self.env_names)
        }

    @property
    def argv(self):
        """Commande et arguments, sans l'enveloppe « cmd /c » de Windows."""
        words = _words(self.raw)
        while (
            len(words) > 2
            and re.search(r"(?i)(\A|[\\/])cmd(\.exe)?\Z", words[0])
            and words[1].lower() == "/c"
        ):
            words = words[2:]
        return words

    @property
    def loopback(self):
        return self.host in LOOPBACK


def _words(conf):
    """Mots de la commande : séparés, en liste, ou dans une seule chaîne comme Cursor l'accepte."""
    command, args = conf.get("command") or [], conf.get("args") or []
    words = [command] if isinstance(command, str) else list(command)
    if isinstance(command, str) and not args and re.search(r"\s", command.strip()):
        try:
            words = shlex.split(command.replace("\\", "\\\\"))
        except ValueError:
            words = command.split()
    return [str(x) for x in (*words, *args)]


def _split(spec, ecosystem):
    if ecosystem == "npm":
        match = re.match(r"(@[^/@]+/[^@]+|[^@]+)(?:@(.+))?\Z", spec)
        return match[1], match[2]
    match = re.match(r"([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?(?:(?:==|@)(.+))?\Z", spec)
    return (re.sub(r"[-_.]+", "-", match[1]).lower(), match[2]) if match else (None, None)


def package_of(command, args):
    """(écosystème, paquet, version) déduits de la commande, sans rien exécuter."""
    base = PureWindowsPath(PurePosixPath(command).name).name.lower()
    tool = re.sub(r"\.(exe|cmd|bat|ps1)\Z", "", base)
    args = [str(x) for x in args]
    if tool == "cmd" and len(args) > 1 and args[0].lower() == "/c":
        return package_of(args[1], args[2:])
    if tool == "uv" and args[:2] == ["tool", "run"]:
        tool, args = "uvx", args[2:]
    if re.fullmatch(r"python[\d.]*|py", tool):
        if "-m" in args[:-1]:
            return ("pypi", *_split(args[args.index("-m") + 1].split(".")[0], "pypi"))
        return None, None, None
    if tool in ("docker", "podman"):
        image = next(
            (x for x in args[1:] if re.fullmatch(r"[a-z0-9.-]+(:\d+)?(/[\w.-]+)+([:@][\w.:-]+)?", x)), None
        )
        if not image:
            return None, None, None
        name, _, tag = (
            image.partition("@")
            if "@" in image
            else image.rpartition(":")
            if ":" in image.split("/")[-1]
            else (image, "", "")
        )
        return "docker", name, tag or None
    if tool in _VALUED:
        ecosystem = "npm" if tool == "npx" else "pypi"
        if tool == "pipx" and args[:1] == ["run"]:
            args = args[1:]
        for option in ("--from", "--spec", "--package"):
            for i, item in enumerate(args):
                if item == option and i + 1 < len(args):
                    return ecosystem, *_split(args[i + 1], ecosystem)
                if item.startswith(option + "="):
                    return ecosystem, *_split(item.split("=", 1)[1], ecosystem)
        skip = False
        for item in args:
            if skip or item.startswith("-"):
                skip = not skip and item in _VALUED[tool]
                continue
            return ecosystem, *_split(item, ecosystem)
        return ecosystem, None, None
    if tool.startswith("mcp-server-"):
        return "pypi", tool, None
    return None, None, None


def _server(agent, scope, name, conf, source):
    url, command = conf.get("url") or conf.get("serverUrl"), conf.get("command")
    kind = str(conf.get("type") or conf.get("transport") or "").lower()
    if url and not command:
        try:
            parts = urlsplit(str(url))
            host, path = parts.hostname, parts.path
        except ValueError:
            host, path = None, ""
        transport = "sse" if kind == "sse" or path.rstrip("/").endswith("/sse") else "http"
        return Server(
            agent, scope, name, transport, source, host=host, raw=conf, env_names=list(conf.get("env") or {})
        )
    if not command:
        return Server(agent, scope, name, "inconnu", source, raw=conf)
    words = _words(conf)
    ecosystem, package, version = package_of(words[0], words[1:])
    return Server(
        agent,
        scope,
        name,
        "inconnu" if url else "stdio",  # adresse et commande ensemble : l'assistant choisit, pas nous
        source,
        ecosystem,
        package,
        version,
        PureWindowsPath(PurePosixPath(words[0]).name).name,
        env_names=list(conf.get("env") or {}),
        raw=conf,
    )


def locations(root, home):
    """(assistant, portée, fichier, format) dans l'ordre documenté."""
    managed = (
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ClaudeCode"
        if os.name == "nt"
        else Path("/etc/claude-code")
    )
    codex = (
        Path(os.environ["CODEX_HOME"])
        if os.environ.get("CODEX_HOME") and home == Path.home()
        else home / ".codex"
    )
    return [
        ("claude", "projet", root / ".mcp.json", "json"),
        ("claude", "utilisateur", home / ".claude.json", "claude"),
        ("claude", "administrateur", managed / "managed-mcp.json", "json"),
        ("codex", "projet", root / ".codex/config.toml", "toml"),
        ("codex", "utilisateur", codex / "config.toml", "toml"),
        ("cursor", "projet", root / ".cursor/mcp.json", "json"),
        ("cursor", "utilisateur", home / ".cursor/mcp.json", "json"),
    ]


def _load(path, form):
    if form == "toml":
        if tomllib is None:
            raise ValueError("Python 3.11 requis pour lire ce fichier TOML")
        return tomllib.loads(path.read_text("utf-8"))
    return json.loads(path.read_text("utf-8-sig"))


def discover(root, home=None, project_only=False):
    """Rend (serveurs, problèmes). Un fichier illisible est un problème, jamais une absence."""
    root, home = Path(root).resolve(), Path(home) if home else Path.home()
    servers, problems = [], []
    for agent, scope, path, form in locations(root, home):
        if (project_only and scope != "projet") or not path.is_file():
            continue
        source = path.relative_to(root).as_posix() if scope == "projet" else f"{agent}:{path.name}"
        try:
            data = _load(path, form)
            tables = [(scope, data.get("mcp_servers" if form == "toml" else "mcpServers") or {})]
            if form == "claude":
                for folder, conf in (data.get("projects") or {}).items():
                    if Path(folder) == root:
                        tables.append(("local", conf.get("mcpServers") or {}))
            servers += [
                _server(agent, level, name, conf, source)
                for level, table in tables
                for name, conf in table.items()
            ]
        except (OSError, ValueError, AttributeError, TypeError):  # aucune valeur citée
            problems.append({"source": source, "motif": "configuration illisible"})
    return servers, problems
