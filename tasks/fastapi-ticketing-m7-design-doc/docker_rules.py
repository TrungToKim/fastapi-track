"""Reads a Dockerfile and a .dockerignore the way Docker does, without Docker. You don't need to
change this file.

The tests check your files by parsing them, not by building the image: no Docker needed.

- `parse_dockerfile(text)`: instructions with their stage, flags and arguments. It follows Docker's
  rules for parser directives, comments (also inside a continued line), line continuations, heredocs
  (`RUN <<EOF` / `COPY <<EOF /dest`), the exec form (a JSON array) and global `ARG` defaults in
  `FROM`.
- `dockerignore_matches(patterns, path)`: whether a path is left out of the build context
  (`*`, `?`, `**`, a directory pattern covers what is inside it, `!` exceptions, the last
  match wins).
- `healthcheck_problem(command)`: why a health check command would pass on a 503 (or None).
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field

FLAG_INSTRUCTIONS = {"FROM", "COPY", "ADD", "RUN", "HEALTHCHECK"}
HEREDOC_INSTRUCTIONS = {"RUN", "COPY", "ADD"}
HEREDOC = re.compile(r"(?:^|\s)<<(-?)([\"']?)([A-Za-z_][A-Za-z0-9_]*)\2")


@dataclass
class Instruction:
    keyword: str  # upper case: FROM, RUN, COPY, ...
    rest: str  # everything after the keyword and the flags, continuation lines joined
    flags: dict[str, list[str]]  # "--from=build" -> {"from": ["build"]}
    line: int  # 1-based line of the keyword
    stage: int  # index of the stage it belongs to (-1 before the first FROM)
    heredocs: list[tuple[str, str]] = field(default_factory=list)  # (word, body)

    @property
    def exec_form(self) -> list[str] | None:
        """The JSON array form (`CMD ["uvicorn", ...]`), or None for the shell form."""
        text = self.rest.strip()
        if not text.startswith("["):
            return None
        try:
            value = json.loads(text)
        except ValueError:
            return None  # Docker falls back to the shell form for anything that isn't valid JSON
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return value
        return None

    def words(self) -> list[str]:
        """The arguments split like a shell would (exec form: the array itself)."""
        form = self.exec_form
        if form is not None:
            return form
        try:
            return shlex.split(self.rest, comments=False)
        except ValueError:
            return self.rest.split()


@dataclass
class Stage:
    index: int
    image: str  # with global ARG defaults substituted; `FROM <stage>` gives that stage's image
    name: str | None
    instructions: list[Instruction]
    parent: int | None = None  # `FROM <earlier stage>`: that stage's index


@dataclass
class Dockerfile:
    instructions: list[Instruction]
    stages: list[Stage]
    global_args: dict[str, str]

    def final(self) -> Stage:
        return self.stages[-1]

    def stage_named(self, ref: str) -> Stage | None:
        for st in self.stages:
            if st.name == ref.lower() or str(st.index) == ref:
                return st
        return None

    def ancestry(self, stage: Stage) -> list[Stage]:
        """The stage and the stages it is built FROM, the root first."""
        chain = [stage]
        while chain[0].parent is not None:
            chain.insert(0, self.stages[chain[0].parent])
        return chain

    def chain_instructions(self, stage: Stage) -> list[Instruction]:
        """Every instruction that shaped this stage's filesystem and settings, in order."""
        return [ins for st in self.ancestry(stage) for ins in st.instructions]


def _split_flags(keyword: str, text: str) -> tuple[dict[str, list[str]], str]:
    flags: dict[str, list[str]] = {}
    if keyword not in FLAG_INSTRUCTIONS:
        return flags, text
    rest = text.lstrip()
    while rest.startswith("--"):
        m = re.match(r"--([A-Za-z][A-Za-z0-9-]*)(?:=(\S*))?(?:\s+|$)", rest)
        if not m:
            break
        flags.setdefault(m.group(1).lower(), []).append(m.group(2) or "")
        rest = rest[m.end() :]
    return flags, rest


def _substitute(text: str, values: dict[str, str]) -> str:
    def repl(m: re.Match[str]) -> str:
        name = m.group(1) or m.group(2)
        return values.get(name) or m.group(0)  # unset or empty: left as is (the test reports it)

    text = re.sub(
        r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?[-+][^}]*)?\}|\$([A-Za-z_][A-Za-z0-9_]*)", repl, text
    )
    return text


def parse_dockerfile(text: str) -> Dockerfile:
    lines = text.splitlines()
    escape = "\\"
    i = 0
    # Parser directives: only at the very top, before any other line.
    while i < len(lines):
        m = re.match(r"^#\s*([a-zA-Z]+)\s*=\s*(.*?)\s*$", lines[i])
        if not m:
            break
        if m.group(1).lower() == "escape" and m.group(2) in ("\\", "`"):
            escape = m.group(2)
        i += 1

    instructions: list[Instruction] = []
    stage = -1
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        start = i + 1
        parts: list[str] = []
        current = raw
        while True:
            body = current.rstrip()
            if body.endswith(escape):
                parts.append(body[:-1])
                i += 1
                # Comment lines and empty lines inside a continuation are dropped, as Docker does.
                while i < len(lines) and (lines[i].strip().startswith("#") or not lines[i].strip()):
                    i += 1
                if i >= len(lines):
                    break
                current = lines[i]
                continue
            parts.append(current)
            i += 1
            break
        logical = " ".join(p.strip() for p in parts).strip()
        m = re.match(r"^([A-Za-z]+)\s*(.*)$", logical)
        if not m:
            continue
        keyword = m.group(1).upper()
        flags, rest = _split_flags(keyword, m.group(2))
        heredocs: list[tuple[str, str]] = []
        if keyword in HEREDOC_INSTRUCTIONS and not rest.lstrip().startswith("["):
            for dash, _q, word in HEREDOC.findall(rest):
                body_lines: list[str] = []
                while i < len(lines):
                    candidate = lines[i].lstrip("\t") if dash else lines[i]
                    i += 1
                    if candidate == word:
                        break
                    body_lines.append(lines[i - 1])
                heredocs.append((word, "\n".join(body_lines)))
        if keyword == "FROM":
            stage += 1
        instructions.append(Instruction(keyword, rest.strip(), flags, start, stage, heredocs))

    global_args: dict[str, str] = {}
    for ins in instructions:
        if ins.stage >= 0:
            break
        if ins.keyword == "ARG":
            for word in ins.words():
                name, _, default = word.partition("=")
                global_args[name] = default

    stages: list[Stage] = []
    for ins in instructions:
        if ins.keyword == "FROM":
            words = _substitute(ins.rest, global_args).split()
            image = words[0] if words else ""
            name = words[2].lower() if len(words) >= 3 and words[1].lower() == "as" else None
            parent = next((st for st in stages if st.name == image.lower()), None)
            if parent is not None:
                stages.append(Stage(len(stages), parent.image, name, [], parent.index))
            else:
                stages.append(Stage(len(stages), image, name, []))
        elif stages:
            stages[-1].instructions.append(ins)
    return Dockerfile(instructions, stages, global_args)


def image_tag(image: str) -> tuple[str, str | None]:
    """("python", "3.14-slim") for "python:3.14-slim"; a digest counts as a pinned tag."""
    if "@sha256:" in image:
        return image.split("@", 1)[0], image.split("@", 1)[1]
    name, sep, tag = image.rpartition(":")
    if not sep or "/" in tag:
        return image, None
    return name, tag


def copy_sources(ins: Instruction) -> list[str]:
    """The source paths of a COPY/ADD (not the destination). A heredoc COPY has none."""
    if ins.heredocs:
        return []
    words = ins.words()
    return words[:-1]


def copy_destination(ins: Instruction) -> str:
    words = ins.words()
    if ins.heredocs:
        # COPY <<EOF /dest : the last word that isn't the heredoc marker
        rest = [w for w in words if not w.startswith("<<")]
        return rest[-1] if rest else ""
    return words[-1] if words else ""


# ---------------------------------------------------------------- .dockerignore


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    out = ""
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if pattern[i : i + 2] == "**":
                i += 2
                if pattern[i : i + 1] == "/":
                    out += "(?:.*/)?"  # "**/" : zero or more directories
                    i += 1
                else:
                    out += ".*"
                continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "[":
            j = pattern.find("]", i + 1)
            if j == -1:
                out += re.escape(c)
            else:
                cls = pattern[i + 1 : j].replace("\\", "\\\\")
                if cls.startswith("!"):
                    cls = "^" + cls[1:]
                out += f"[{cls}]"
                i = j
        elif c == "\\" and i + 1 < len(pattern):
            i += 1
            out += re.escape(pattern[i])
        else:
            out += re.escape(c)
        i += 1
    return re.compile(f"^{out}$")


def _clean(pattern: str) -> str:
    p = pattern.strip()
    while p.startswith("/"):
        p = p[1:]
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def read_dockerignore(text: str) -> list[str]:
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def dockerignore_matches(patterns: list[str], path: str) -> bool:
    """True when `path` (relative to the build context, with /) is left out of the context."""
    parts = path.strip("/").split("/")
    candidates = ["/".join(parts[: k + 1]) for k in range(len(parts))]  # the path and its parents
    ignored = False
    for raw in patterns:
        negate = raw.startswith("!")
        pattern = _clean(raw[1:] if negate else raw)
        if not pattern:
            continue
        rx = _pattern_regex(pattern)
        if any(rx.match(c) for c in candidates):
            ignored = not negate
    return ignored


# ---------------------------------------------------------------- health check commands


def healthcheck_problem(command: str) -> str | None:
    """Why this health check command could exit 0 on a 503, or None when it checks the status."""
    text = command
    if re.search(r"\|\|\s*(true|exit\s+0|:)\b", text) or re.search(r";\s*exit\s+0\s*$", text):
        return "it ends with `|| true` / `exit 0`, so it passes whatever the app answers"
    if re.search(r"(^|[\s/\"'])curl\b", text):
        if re.search(r"(\s--fail(-with-body)?\b)|(\s-[a-zA-Z]*f[a-zA-Z]*\b)", text):
            return None
        return "curl exits 0 on a 503 unless you pass -f (--fail)"
    if re.search(r"(^|[\s/\"'])wget\b", text):
        return None  # wget exits non-zero (8) when the server answers with an error status
    if "urlopen" in text:
        # urllib raises HTTPError for 4xx/5xx; swallowing it turns every answer into a pass.
        if re.search(r"\bexcept\b", text) and not re.search(r"exit\(\s*1\s*\)|\braise\b", text):
            return "the `except` swallows the HTTPError that urlopen raises on a 503"
        return None
    if re.search(r"raise_for_status|is_success|status_code|\.status\b", text):
        if re.search(r"raise_for_status|exit\(|\bassert\b|\braise\b", text):
            return None
        return "the status is read but never turned into a non-zero exit code"
    if re.search(r"httpx|requests|http\.client", text):
        return "an HTTP request alone exits 0 on a 503: check the status code"
    return (
        "can't see an HTTP request that checks the status code "
        "(use urllib's urlopen, curl -f or wget)"
    )


def healthcheck_target(command: str) -> tuple[str | None, str | None]:
    """(port, path) of the first http://host:port/path URL in the command, or of an
    http.client `HTTPConnection('host', port)` plus `request('GET', '/path')`."""
    m = re.search(
        r"https?://(?:127\.0\.0\.1|localhost|0\.0\.0\.0)(?::(\d+))?(/[A-Za-z0-9_/-]*)?", command
    )
    if m:
        return m.group(1) or "80", m.group(2) or "/"
    conn = re.search(
        r"HTTPConnection\(\s*['\"](?:127\.0\.0\.1|localhost)['\"]\s*(?:,\s*(?:port\s*=\s*)?(\d+))?",
        command,
    )
    req = re.search(r"\.request\(\s*['\"]GET['\"]\s*,\s*['\"](/[A-Za-z0-9_/-]*)['\"]", command)
    if conn and req:
        return conn.group(1) or "80", req.group(1)
    return None, None


# Tools a health check command can run, and what has to be in the image for it.
STDLIB_HTTP = ("urlopen", "http.client")


def healthcheck_tool_problem(command: str, installed: set[str]) -> str | None:
    """Why the command can't run in the image (`installed`: tools an apt-get/apk line adds)."""
    for tool in ("curl", "wget"):
        if re.search(rf"(^|[\s/\"']){tool}\b", command) and tool not in installed:
            return (
                f"{tool} is not in the slim Python image (and nothing installs it): the check "
                "fails on every run. Use Python's urllib.request.urlopen."
            )
    for module in ("httpx", "requests", "aiohttp"):
        if re.search(rf"\bimport\s+{module}\b|\bfrom\s+{module}\b", command):
            return (
                f"{module} is not a production dependency (httpx is in the dev group, which "
                "`--no-dev` leaves out): the check fails on every run. Use urllib.request.urlopen."
            )
    return None


def installed_tools(instructions: list[Instruction]) -> set[str]:
    """Packages an `apt-get install` / `apk add` in these RUN lines adds."""
    found: set[str] = set()
    for ins in instructions:
        if ins.keyword != "RUN":
            continue
        pattern = r"(?:apt-get|apt)\s+install\s+([^&;|]*)|apk\s+add\s+([^&;|]*)"
        for m in re.finditer(pattern, ins.rest):
            found |= {w for w in (m.group(1) or m.group(2) or "").split() if not w.startswith("-")}
    return found


# ---------------------------------------------------------------- secrets

SECRET_TOKENS = {
    "KEY", "SECRET", "SECRETS", "PASS", "PASSWD", "PASSWORD", "PWD", "TOKEN", "AUTH",
    "CREDENTIAL", "CREDENTIALS", "PRIVATE", "APIKEY", "DSN", "SALT",
}  # fmt: skip
CONNECTION_STRING_NAMES = {
    "DATABASE_URL",
    "DB_URL",
    "POSTGRES_URL",
    "REDIS_URL",
    "SQLALCHEMY_DATABASE_URI",
}
URL_WITH_PASSWORD = re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@", re.IGNORECASE)


def secret_name(name: str) -> bool:
    upper = name.upper()
    tokens = set(re.split(r"[_\-.]+", upper))
    if tokens & SECRET_TOKENS:
        return True
    if upper in CONNECTION_STRING_NAMES or upper.endswith("_DSN"):
        return True
    return any(s in upper for s in ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "PGPASS", "APIKEY"))


def env_pairs(ins: Instruction) -> list[tuple[str, str]]:
    """(name, value) pairs of an ENV or ARG instruction (both `K=V` forms and the old `ENV K V`)."""
    words = ins.words()
    if ins.keyword == "ENV" and words and "=" not in words[0]:
        return [(words[0], " ".join(words[1:]))]
    pairs = []
    for w in words:
        name, _, value = w.partition("=")
        pairs.append((name, value))
    return pairs
