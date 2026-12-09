"""The Dockerfile, checked by parsing it (nothing is built)."""

import re
from pathlib import PurePosixPath

from conftest import APP_PORT, cmd_problems, final_cmd
from docker_rules import (
    URL_WITH_PASSWORD,
    Dockerfile,
    Instruction,
    Stage,
    copy_destination,
    copy_sources,
    env_pairs,
    healthcheck_problem,
    healthcheck_target,
    healthcheck_tool_problem,
    image_tag,
    installed_tools,
    secret_name,
)

UV_IMAGE = "ghcr.io/astral-sh/uv"
DEV_FLAGS = {"--dev", "--all-groups", "--only-dev"}
TRUE = ("1", "true", "yes")


def runs(instructions: list[Instruction]) -> list[Instruction]:
    return [i for i in instructions if i.keyword == "RUN"]


def run_text(ins: Instruction) -> str:
    return " ".join([ins.rest, *(body for _, body in ins.heredocs)])


def commands(ins: Instruction) -> list[str]:
    """The separate shell commands of a RUN (split on &&, ||, ; and newlines)."""
    return [c.strip() for c in re.split(r"&&|\|\||;|\n", run_text(ins)) if c.strip()]


def env_of(instructions: list[Instruction]) -> dict[str, str]:
    env: dict[str, str] = {}
    for ins in instructions:
        if ins.keyword == "ENV":
            env.update(env_pairs(ins))
    return env


def is_venv_path(path: str, env: dict[str, str]) -> bool:
    clean = path.rstrip("/")
    return "venv" in PurePosixPath(clean).name or clean == env.get("UV_PROJECT_ENVIRONMENT")


def venv_copies(df: Dockerfile) -> list[tuple[Instruction, Stage]]:
    """COPY --from=<stage> lines that bring a virtual environment into the runtime image."""
    found = []
    for ins in df.chain_instructions(df.final()):
        if ins.keyword != "COPY":
            continue
        for ref in ins.flags.get("from", []):
            source = df.stage_named(ref)
            if source is None:
                continue
            env = env_of(df.chain_instructions(source))
            if any(is_venv_path(s, env) for s in copy_sources(ins)):
                found.append((ins, source))
    return found


def dependency_stages(df: Dockerfile) -> list[Stage]:
    """The stages whose installs end up in the runtime image: the stages its venv comes from and
    the stages it is built FROM (with their ancestors). A test stage nothing copies is not one."""
    reached: dict[int, Stage] = {}
    for _ins, source in venv_copies(df):
        for st in df.ancestry(source):
            reached[st.index] = st
    for st in df.ancestry(df.final()):
        reached[st.index] = st
    return [reached[i] for i in sorted(reached)]


def uv_syncs(df: Dockerfile, stages: list[Stage]) -> list[tuple[Stage, Instruction, str]]:
    return [
        (st, ins, cmd)
        for st in stages
        for ins in runs(st.instructions)
        for cmd in commands(ins)
        if re.search(r"\buv\s+sync\b", cmd)
    ]


def python_minor(image: str) -> str | None:
    name, tag = image_tag(image)
    if not name.endswith("python") or not tag:
        return None
    m = re.match(r"(\d+\.\d+)", tag)
    return m.group(1) if m else None


def writable_mode(mode: str) -> bool:
    """chmod modes that let group or others write (or everyone, for symbolic +w without who)."""
    if re.fullmatch(r"[0-7]{3,4}", mode):
        return any(d in "2367" for d in mode[-2:])
    return any(
        "w" in perms and (who == "" or set(who) & set("goa"))
        for who, perms in re.findall(r"([ugoa]*)[+=]([rwxXst]*)", mode)
    )


def test_two_stages_from_pinned_images(dockerfile: Dockerfile) -> None:
    stages = dockerfile.stages
    assert len(stages) >= 2, (
        "Use a multi-stage build: a build stage that installs the dependencies with uv, and a slim "
        "runtime stage that copies only the virtual environment and the code."
    )
    for st in stages:
        if st.parent is not None:
            continue  # FROM <earlier stage>: checked through that stage
        assert "$" not in st.image, (
            f"FROM {st.image}: the ARG it uses has no default (ARG PYTHON_VERSION=3.14)"
        )
        _name, tag = image_tag(st.image)
        assert tag and tag != "latest", (
            f"FROM {st.image}: pin the image to a version tag (python:3.14-slim), never latest"
        )
    final = dockerfile.final()
    assert not final.image.startswith(UV_IMAGE), "the runtime stage must not be the uv image"
    _name, tag = image_tag(final.image)
    assert tag and ("slim" in tag or "alpine" in tag), (
        f"The runtime stage uses {final.image}. Use a slim image (python:3.14-slim): the full "
        "image brings compilers and hundreds of MB the app never uses."
    )
    versions = {python_minor(st.image) for st in dependency_stages(dockerfile)} - {None}
    assert len(versions) <= 1, (
        f"The stages use different Python versions {sorted(versions)}: the virtual environment "
        "built in one only works with the same Python in the other."
    )


def test_uv_comes_from_a_pinned_image(dockerfile: Dockerfile) -> None:
    sources = [st.image for st in dockerfile.stages if st.image.startswith(UV_IMAGE)]
    for ins in dockerfile.instructions:
        if ins.keyword == "COPY":
            sources += [f for f in ins.flags.get("from", []) if f.startswith(UV_IMAGE)]
    assert sources, f"Get uv from its official image: COPY --from={UV_IMAGE}:<version> /uv /bin/uv"
    for image in sources:
        _name, tag = image_tag(image)
        assert tag and tag != "latest", f"{image}: pin uv to a version (for example uv:0.13.8)"


def test_no_pip(dockerfile: Dockerfile) -> None:
    for ins in dockerfile.instructions:
        if ins.keyword == "RUN" and re.search(r"\b(pip3?|uv\s+pip)\s+install\b", run_text(ins)):
            raise AssertionError(
                f"line {ins.line}: `{ins.rest[:80]}`. Install with `uv sync --locked --no-dev`: "
                "pip ignores uv.lock, so the image gets whatever versions are newest that day."
            )


def test_dependencies_installed_from_the_lock_without_dev_tools(dockerfile: Dockerfile) -> None:
    stages = [st for st in dependency_stages(dockerfile) if st is not dockerfile.final()]
    found = uv_syncs(dockerfile, stages)
    assert found, (
        "The build stage the runtime copies its venv from must install the dependencies with "
        "`uv sync --locked --no-dev` (COPY --from=build /app/.venv /app/.venv)"
    )
    for ins in dockerfile.instructions:
        if ins.keyword != "RUN":
            continue
        for cmd in commands(ins):
            if re.search(r"\buv\s+lock\b", cmd) and not re.search(r"--check|--locked", cmd):
                raise AssertionError(
                    f"line {ins.line}: `{cmd[:60]}` rewrites uv.lock during the build, so "
                    "`--locked` checks a lock nobody reviewed. Lock on your machine and commit it."
                )
    for st, ins, cmd in found:
        words = cmd.split()
        env = env_of(dockerfile.chain_instructions(st))
        before = commands(ins)[: commands(ins).index(cmd)]
        checked = any(re.search(r"\buv\s+lock\b.*--check", c) for c in before)
        locked = (
            "--locked" in words
            or env.get("UV_LOCKED", "").lower() in TRUE
            or (checked and "--frozen" in words)  # `uv lock --check && uv sync --frozen`
        )
        assert locked, (
            f"line {ins.line}: `{cmd[:80]}` needs --locked: it installs exactly uv.lock and "
            "fails the build when uv.lock no longer matches pyproject.toml."
            + (" (--frozen skips that check.)" if "--frozen" in words else "")
        )
        no_dev = "--no-dev" in words or env.get("UV_NO_DEV", "").lower() in TRUE
        assert no_dev, (
            f"line {ins.line}: `{cmd[:80]}`: add --no-dev: pytest, ruff and the other dev tools "
            "don't belong in the production image"
        )
        bad = DEV_FLAGS & set(words)
        if "--group" in words or "--only-group" in words:
            bad.add("--group")
        assert not bad, f"line {ins.line}: {sorted(bad)} installs development dependencies"


def test_dependencies_before_the_code(dockerfile: Dockerfile) -> None:
    stages = [st for st in dependency_stages(dockerfile) if st is not dockerfile.final()]
    syncs = uv_syncs(dockerfile, stages)
    assert syncs, "no `uv sync` in a build stage"
    stage, first, _cmd = syncs[0]
    available: set[str] = set()
    for ins in dockerfile.chain_instructions(stage):
        if ins is first:
            break
        if ins.keyword in ("COPY", "ADD") and not ins.flags.get("from"):
            for src in copy_sources(ins):
                clean = src.removeprefix("./").rstrip("/")
                assert clean not in (".", "app", "*"), (
                    f"line {ins.line}: `COPY {ins.rest}` comes before `uv sync`. Copy "
                    "pyproject.toml and uv.lock first, install, then copy the code: a code change "
                    "then reuses the cached dependency layer."
                )
                available.add(PurePosixPath(clean).name)
    mounts = " ".join(first.flags.get("mount", []))
    for needed in ("pyproject.toml", "uv.lock"):
        assert needed in available or needed in mounts, (
            f"`uv sync` (line {first.line}) runs before {needed} is in the build stage"
        )


def test_runtime_stage_gets_the_venv_and_no_uv(dockerfile: Dockerfile) -> None:
    final = dockerfile.final()
    copies = venv_copies(dockerfile)
    assert copies, (
        "Copy the virtual environment from the build stage: COPY --from=build /app/.venv /app/.venv"
    )
    chain = dockerfile.chain_instructions(final)
    for ins in runs(chain):
        assert not re.search(r"\buv\s+(sync|pip)\b", run_text(ins)), (
            f"line {ins.line}: install in the build stage, not in the runtime stage"
        )
    for ins in chain:
        if ins.keyword != "COPY":
            continue
        from_uv_image = any(f.startswith(UV_IMAGE) for f in ins.flags.get("from", []))
        uv_binary = any(PurePosixPath(s).name in ("uv", "uvx") for s in copy_sources(ins))
        assert not (from_uv_image or uv_binary), (
            f"line {ins.line}: the runtime image doesn't need uv: it only runs the venv"
        )
    venv_dirs = [copy_destination(ins).rstrip("/") for ins, _ in copies]
    path = env_of(chain).get("PATH", "")
    argv = final_cmd(dockerfile) or []
    on_path = any(f"{d}/bin" in path for d in venv_dirs)
    assert on_path or (argv and any(argv[0].startswith(f"{d}/bin/") for d in venv_dirs)), (
        f'Put the venv first on PATH (ENV PATH="{venv_dirs[0]}/bin:$PATH"), so `uvicorn` and '
        "`alembic` come from it"
    )


def test_runtime_stage_has_the_code_and_the_migrations(dockerfile: Dockerfile) -> None:
    copied: set[str] = set()
    for ins in dockerfile.chain_instructions(dockerfile.final()):
        if ins.keyword in ("COPY", "ADD") and not ins.flags.get("from"):
            copied |= {s.removeprefix("./").rstrip("/") for s in copy_sources(ins)}
    if "." in copied:
        return  # everything not excluded by .dockerignore (test_dockerignore checks that file)
    for needed in ("app", "alembic.ini", "migrations"):
        assert needed in copied, (
            f"The runtime image needs {needed}: the migrate service runs the same image "
            "(`alembic upgrade head`)."
            if needed != "app"
            else "The runtime image needs the app code: COPY app ./app"
        )


def test_runs_as_a_non_root_user(dockerfile: Dockerfile) -> None:
    final = dockerfile.final()
    chain = dockerfile.chain_instructions(final)
    users = [ins for ins in chain if ins.keyword == "USER"]
    assert users, (
        "The runtime stage has no USER, so the app runs as root. Create a user "
        "(RUN useradd --system --uid 10001 app) and switch to it (USER app)."
    )
    args = dict(dockerfile.global_args)
    for ins in chain:
        if ins.keyword == "ARG":
            for word in ins.words():
                name, _, default = word.partition("=")
                args[name] = default or args.get(name, "")
    raw = users[-1].rest.split(":")[0].strip()
    user = re.sub(
        r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: args.get(m.group(1), m.group(0)), raw
    )
    assert "$" not in user, f"USER {raw}: the ARG it uses has no default"
    assert user not in ("root", "0"), f"USER {user} is root"
    if not user.isdigit() and user != "nobody":
        created = any(
            re.search(rf"\b(useradd|adduser)\b.*\b{re.escape(user)}\b", run_text(ins))
            for ins in runs(chain)
        )
        assert created, f"USER {user}: create that user in the runtime stage (useradd)"


def test_code_stays_owned_by_root(dockerfile: Dockerfile) -> None:
    final = dockerfile.final()
    for ins in final.instructions:
        if ins.keyword in ("COPY", "ADD"):
            assert "chown" not in ins.flags, (
                f"line {ins.line}: --chown makes the code writable by the app user. Keep it "
                "owned by root: a compromised app then can't rewrite itself."
            )
            for mode in ins.flags.get("chmod", []):
                assert not writable_mode(mode), (
                    f"line {ins.line}: --chmod={mode} lets other users write the code. Keep the "
                    "default (read-only for the app user)."
                )
        if ins.keyword == "RUN":
            text = run_text(ins)
            for target in owned_paths(text):
                assert target.rstrip("/") == upload_dir(dockerfile), (
                    f"line {ins.line}: {target} given to the app user. Keep the code owned by "
                    "root: only the upload folder (UPLOAD_DIR) is the app's to write."
                )
            for mode in re.findall(r"\bchmod\s+(?:-\w+\s+)*(\S+)", text):
                assert not writable_mode(mode), (
                    f"line {ins.line}: chmod {mode} lets the app user (or anyone) write the code"
                )


def test_cmd_starts_uvicorn_in_exec_form(dockerfile: Dockerfile) -> None:
    argv = final_cmd(dockerfile)
    assert argv is not None, (
        "Write CMD (and ENTRYPOINT, if any) in exec form, a JSON array: "
        'CMD ["uvicorn", "app.main:create_app", "--factory", ...]. The shell form runs /bin/sh -c, '
        "which may not pass "
        "SIGTERM on to Uvicorn."
    )
    problems = cmd_problems(argv)
    assert not problems, f"CMD {argv}: {problems[0]}"
    workers = env_of(dockerfile.chain_instructions(dockerfile.final())).get("WEB_CONCURRENCY")
    assert workers in (None, "1"), (
        f"ENV WEB_CONCURRENCY={workers}: uvicorn uses it as the default --workers. One process "
        "per container."
    )


SECRET_ASSIGNMENT = re.compile(r"(?<![\w-])([A-Za-z_][A-Za-z0-9_]*)=([^\s$\"'][^\s]*)")


def test_no_secrets_in_the_image(dockerfile: Dockerfile) -> None:
    for ins in dockerfile.instructions:
        if ins.keyword in ("ENV", "ARG"):
            for name, value in env_pairs(ins):
                assert not secret_name(name), (
                    f"line {ins.line}: {ins.keyword} {name}. ENV and ARG values are stored in the "
                    "image (docker history, docker inspect). Pass secrets at run time "
                    "(Compose environment:, the platform's secret store)."
                )
                assert not URL_WITH_PASSWORD.search(value), (
                    f"line {ins.line}: {name} holds a URL with a password; that is a secret too"
                )
        if ins.keyword == "RUN":
            text = run_text(ins)
            assert not URL_WITH_PASSWORD.search(text), (
                f"line {ins.line}: a URL with a password in a RUN is stored in the layer and in "
                "`docker history`"
            )
            for name, _value in SECRET_ASSIGNMENT.findall(text):
                assert not secret_name(name), (
                    f"line {ins.line}: {name}=... in a RUN ends up in `docker history` (or in a "
                    "file in the layer). Secrets come at run time; a build-time secret uses "
                    "RUN --mount=type=secret."
                )


def test_no_env_file_in_the_image(dockerfile: Dockerfile) -> None:
    def is_env_file(path: str) -> bool:
        name = PurePosixPath(path).name
        return (name == ".env" or name.startswith(".env.")) and name != ".env.example"

    for ins in dockerfile.instructions:
        if ins.keyword in ("COPY", "ADD"):
            for src in copy_sources(ins):
                assert not is_env_file(src), f"line {ins.line}: never copy {src} into the image"
            if ins.heredocs:
                dest = copy_destination(ins)
                assert not is_env_file(dest), (
                    f"line {ins.line}: a heredoc that writes {dest} bakes secrets into a layer"
                )
                for _word, body in ins.heredocs:
                    secret_lines = [
                        line
                        for line in body.splitlines()
                        if URL_WITH_PASSWORD.search(line)
                        or ("=" in line and secret_name(line.split("=", 1)[0].strip()))
                    ]
                    assert not secret_lines, (
                        f"line {ins.line}: the heredoc writes secrets into the image: "
                        f"{secret_lines[0][:60]}"
                    )
        if ins.keyword == "RUN":
            assert not re.search(r"(>>?|\btee\b(\s+-a)?)\s*\S*\.env\b", run_text(ins)), (
                f"line {ins.line}: writing a .env file during the build bakes it into a layer"
            )


def test_healthcheck_checks_the_status_code(dockerfile: Dockerfile) -> None:
    checks = [
        i for i in dockerfile.chain_instructions(dockerfile.final()) if i.keyword == "HEALTHCHECK"
    ]
    if not checks or checks[-1].rest.upper().startswith("NONE"):
        return  # optional in the Dockerfile; compose.yaml has the app's healthcheck
    rest = re.sub(r"^CMD\s+", "", checks[-1].rest, flags=re.IGNORECASE)
    command = " ".join(Instruction("CMD", rest, {}, 0, 0).words())
    problem = healthcheck_problem(command) or healthcheck_tool_problem(
        command, installed_tools(dockerfile.chain_instructions(dockerfile.final()))
    )
    assert problem is None, f"HEALTHCHECK: {problem}"
    port, path = healthcheck_target(command)
    assert port == APP_PORT and path in ("/healthz", "/readyz"), (
        f"HEALTHCHECK should call http://127.0.0.1:{APP_PORT}/healthz "
        f"(got port {port}, path {path})"
    )


def runtime_env(df: Dockerfile) -> dict[str, str]:
    return env_of(df.chain_instructions(df.final()))


def upload_dir(df: Dockerfile) -> str | None:
    value = runtime_env(df).get("UPLOAD_DIR")
    return value.rstrip("/") if value else None


def owned_paths(text: str) -> list[str]:
    """Paths a RUN gives to someone (chown, or install -o): the code must never be one of them."""
    paths: list[str] = []
    for command in re.split(r"&&|;|\|\|", text):
        words = command.split()
        if not words:
            continue
        if words[0] == "chown":
            args = [w for w in words[1:] if not w.startswith("-")]
            paths += args[1:]
        if words[0] == "install" and any(w == "-o" or w.startswith("--owner") for w in words):
            skip = False
            for w in words[1:]:
                if skip:
                    skip = False
                    continue
                if w in ("-o", "-g", "-m"):
                    skip = True
                    continue
                if not w.startswith("-"):
                    paths.append(w)
    return paths


def test_the_upload_folder_is_the_apps_only_writable_place(dockerfile: Dockerfile) -> None:
    folder = upload_dir(dockerfile)
    assert folder and folder.startswith("/"), (
        "Set ENV UPLOAD_DIR to an absolute folder in the runtime stage (for example "
        "/data/uploads): the images go there, and compose mounts a volume on it"
    )
    workdir = "/"
    for ins in dockerfile.chain_instructions(dockerfile.final()):
        if ins.keyword == "WORKDIR":
            workdir = ins.rest.strip()
    assert not (folder + "/").startswith(workdir.rstrip("/") + "/") or workdir == "/", (
        f"UPLOAD_DIR={folder} is inside the code folder {workdir}: keep user data apart from "
        "the code"
    )
    given = [
        target.rstrip("/")
        for ins in runs(dockerfile.chain_instructions(dockerfile.final()))
        for target in owned_paths(run_text(ins))
    ]
    assert folder in given, (
        f"Create {folder} owned by the app user in the runtime stage (`install -d -o app -g app "
        f"{folder}`, or mkdir and chown it): a volume mounted there starts with that owner, and "
        "the app (not root) must be able to write its images"
    )
