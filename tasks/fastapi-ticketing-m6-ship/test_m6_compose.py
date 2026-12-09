"""compose.yaml: db, a one-off migrate step, and the app, started in the right order.

Parsed with PyYAML's safe_load, which applies anchors and merge keys (`<<: *app`) like Compose.
"""

import re
import shlex
from typing import Any

import pytest
from conftest import APP_PORT, cmd_problems, final_cmd, flag_value
from docker_rules import (
    Dockerfile,
    healthcheck_problem,
    healthcheck_target,
    healthcheck_tool_problem,
    image_tag,
    installed_tools,
)


def service(compose: dict[str, Any], name: str) -> dict[str, Any]:
    services = compose["services"]
    assert name in services, (
        f"compose.yaml needs a `{name}` service (db, migrate, app); it has {sorted(services)}"
    )
    value = services[name]
    assert isinstance(value, dict), f"services.{name} must be a map"
    return value


def command_words(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return shlex.split(str(value))


def depends_on(svc: dict[str, Any], name: str) -> dict[str, Any]:
    deps = svc.get("depends_on")
    assert deps is not None, f"{name} has no depends_on"
    assert isinstance(deps, dict), (
        f"{name}: the short form `depends_on: [db]` only waits for the container to start, not for "
        "PostgreSQL to accept connections. Use the long form with a condition:\n"
        "    depends_on:\n      db:\n        condition: service_healthy"
    )
    return deps


def condition(deps: dict[str, Any], target: str) -> str | None:
    entry = deps.get(target)
    if isinstance(entry, dict):
        return entry.get("condition")
    return None


def healthcheck_command(svc: dict[str, Any]) -> str:
    test = (svc.get("healthcheck") or {}).get("test")
    if isinstance(test, list):
        if test and test[0] in ("CMD", "CMD-SHELL"):
            test = test[1:]
        return " ".join(str(t) for t in test)
    return str(test or "")


def seconds(value: Any, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, int | float):
        return float(value)
    total = 0.0
    for amount, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|us|h|m|s)", str(value)):
        total += float(amount) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001, "us": 1e-6}[unit]
    return total


def environment(svc: dict[str, Any]) -> dict[str, str]:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(item.split("=", 1) if "=" in item else (item, "") for item in env)
    return {str(k): str(v) for k, v in env.items()}


def normalized_build(
    svc: dict[str, Any], last_stage: str | None
) -> tuple[str, str, str | None] | None:
    """(context, dockerfile, target); a target naming the Dockerfile's last stage is no target."""
    build = svc.get("build")
    if build is None:
        return None
    if isinstance(build, str):
        return (build.rstrip("/") or ".", "Dockerfile", None)
    context = str(build.get("context", ".")).rstrip("/") or "."
    target = build.get("target")
    if target is not None and last_stage is not None and str(target).lower() == last_stage:
        target = None
    return (context, str(build.get("dockerfile", "Dockerfile")), target)


def image_entrypoint(dockerfile: Dockerfile) -> list[str]:
    entry: list[str] = []
    for ins in dockerfile.chain_instructions(dockerfile.final()):
        if ins.keyword == "ENTRYPOINT":
            entry = ins.exec_form or ins.words()
    return entry


def app_argv(compose: dict[str, Any], dockerfile: Dockerfile) -> list[str] | None:
    """What the app container runs: compose's command (and entrypoint) if set, else the image's.
    A compose `command` replaces CMD and keeps the image's ENTRYPOINT."""
    app = service(compose, "app")
    if app.get("command") is None and app.get("entrypoint") is None:
        return final_cmd(dockerfile)
    if app.get("entrypoint") is not None:
        entry = command_words(app.get("entrypoint"))
    else:
        entry = image_entrypoint(dockerfile)
    return [*entry, *command_words(app.get("command"))]


def test_db_is_pinned_healthchecked_and_keeps_its_data(compose: dict[str, Any]) -> None:
    db = service(compose, "db")
    for port in db.get("ports") or []:
        if isinstance(port, dict):
            host_ip = str(port.get("host_ip", ""))
        else:
            parts = str(port).rsplit(":", 2)
            host_ip = parts[0].strip("[]") if len(parts) == 3 else ""
        assert host_ip in ("127.0.0.1", "::1", "localhost"), (
            f"db publishes {port!r} on every interface: anyone who reaches your machine reaches "
            "PostgreSQL. The app needs no published port; for local tools use "
            '"127.0.0.1:5432:5432".'
        )
    name, tag = image_tag(str(db.get("image", "")))
    assert name.endswith("postgres") and tag and tag != "latest", (
        f"db: use a pinned PostgreSQL image (postgres:18-alpine), got {db.get('image')!r}"
    )
    assert "pg_isready" in healthcheck_command(db), (
        "db needs a healthcheck with pg_isready, or `service_healthy` has nothing to wait for"
    )
    targets = []
    for v in db.get("volumes") or []:
        targets.append(
            v.split(":")[1] if isinstance(v, str) and ":" in v else (v or {}).get("target")
        )
    assert any(t in ("/var/lib/postgresql", "/var/lib/postgresql/data") for t in targets), (
        "db: mount a named volume at /var/lib/postgresql (PostgreSQL 18 images; "
        "/var/lib/postgresql/data before 18), or the data is lost with the container"
    )


def test_migrate_runs_once_from_the_app_image(
    compose: dict[str, Any], dockerfile: Dockerfile
) -> None:
    migrate, app = service(compose, "migrate"), service(compose, "app")
    last = dockerfile.final().name
    same_build = normalized_build(migrate, last) is not None and normalized_build(
        migrate, last
    ) == normalized_build(app, last)
    same_image = migrate.get("image") is not None and migrate.get("image") == app.get("image")
    assert same_build or same_image, (
        "migrate must run the image the app runs (the same build, or the same image name): the "
        "migrations ship with the code that needs them"
    )
    url = environment(migrate).get("DATABASE_URL", "")
    assert re.search(r"@db(:\d+)?/", url), (
        "migrate needs DATABASE_URL pointing at the db service (the settings have no default)"
    )
    words = command_words(migrate.get("command"))
    assert "alembic" in " ".join(words) and "upgrade" in words, (
        f"migrate: command should apply the migrations (alembic upgrade head), got {words}"
    )
    assert condition(depends_on(migrate, "migrate"), "db") == "service_healthy", (
        "migrate must wait for db with condition: service_healthy"
    )
    restart = str(migrate.get("restart", "no"))
    assert restart in ("no", "on-failure") or restart.startswith("on-failure:"), (
        f"migrate is a one-off job: restart: {restart} would run it again and again"
    )


def test_app_waits_for_a_healthy_db_and_a_finished_migration(compose: dict[str, Any]) -> None:
    deps = depends_on(service(compose, "app"), "app")
    assert condition(deps, "db") == "service_healthy", (
        "app must wait for db: condition: service_healthy"
    )
    assert condition(deps, "migrate") == "service_completed_successfully", (
        "app must wait for migrate: condition: service_completed_successfully (never start on an "
        "old schema, or after a failed migration)"
    )


def test_app_does_not_migrate_itself(compose: dict[str, Any]) -> None:
    app = service(compose, "app")
    words = command_words(app.get("command")) + command_words(app.get("entrypoint"))
    assert "alembic" not in " ".join(words), (
        "app's command runs the migrations: every app instance would migrate at startup. Leave "
        "it to the migrate service."
    )


def test_app_command_override_follows_the_rules(
    compose: dict[str, Any], dockerfile: Dockerfile
) -> None:
    app = service(compose, "app")
    if app.get("command") is None and app.get("entrypoint") is None:
        return  # the image's CMD runs (test_dockerfile checks it)
    argv = app_argv(compose, dockerfile) or []
    problems = cmd_problems(argv)
    assert not problems, f"app's command {argv} replaces the image's CMD: {problems[0]}"
    workers = environment(app).get("WEB_CONCURRENCY")
    assert workers in (None, "1"), "WEB_CONCURRENCY is uvicorn's default --workers: one process"


def test_app_reaches_db_by_service_name(compose: dict[str, Any]) -> None:
    url = environment(service(compose, "app")).get("DATABASE_URL", "")
    assert url, "app needs DATABASE_URL in its environment"
    assert re.search(r"@db(:\d+)?/", url), (
        f"DATABASE_URL={url}: inside the Compose network the database is the host `db`, not "
        "localhost (that is the app's own container)"
    )
    assert url.startswith("postgresql+asyncpg://"), "the app uses the asyncpg driver"


def test_app_healthcheck_checks_the_status_code(
    compose: dict[str, Any], dockerfile: Dockerfile
) -> None:
    command = healthcheck_command(service(compose, "app"))
    assert command, "app needs a healthcheck (it calls /readyz or /healthz)"
    problem = healthcheck_problem(command) or healthcheck_tool_problem(
        command, installed_tools(dockerfile.chain_instructions(dockerfile.final()))
    )
    assert problem is None, f"app healthcheck: {problem}"
    port, path = healthcheck_target(command)
    assert port == APP_PORT and path in ("/readyz", "/healthz"), (
        f"app healthcheck should call http://127.0.0.1:{APP_PORT}/readyz "
        f"(got port {port}, path {path})"
    )


def test_stop_settings_fit_the_shutdown(compose: dict[str, Any], dockerfile: Dockerfile) -> None:
    app = service(compose, "app")
    assert app.get("init") is True, (
        "app: init: true starts a tiny init as PID 1 that forwards signals and reaps zombies"
    )
    argv = app_argv(compose, dockerfile)
    if argv is None or flag_value(argv, "--timeout-graceful-shutdown") is None:
        pytest.fail("the app's command needs --timeout-graceful-shutdown (test_dockerfile)")
    timeout = float(flag_value(argv, "--timeout-graceful-shutdown") or 0)
    drain = float(re.sub(r"[^0-9.]", "", environment(app).get("DRAIN_SECONDS", "2")) or 2)
    grace = seconds(app.get("stop_grace_period"), 10.0)
    assert grace >= drain + timeout + 1, (
        f"stop_grace_period is {grace:g} s, but the shutdown may take DRAIN_SECONDS ({drain:g}) + "
        f"--timeout-graceful-shutdown ({timeout:g}) s: SIGKILL would come first. Raise "
        "stop_grace_period (it is 10 s by default), leaving a second or more to spare."
    )


def test_the_jwt_secret_comes_from_the_environment(compose: dict[str, Any]) -> None:
    value = environment(service(compose, "app")).get("JWT_SECRET")
    assert value, "app needs JWT_SECRET (the settings refuse to start without it)"
    assert re.fullmatch(r"\$\{JWT_SECRET(:?\?[^}]*)?\}", value.strip()), (
        f"JWT_SECRET: {value!r}. Take it from the environment, with no default: "
        "`${JWT_SECRET:?set JWT_SECRET}`. A secret written in compose.yaml is committed with it."
    )


def test_images_live_on_a_named_volume(compose: dict[str, Any], dockerfile: Dockerfile) -> None:
    from test_m6_dockerfile import upload_dir

    app = service(compose, "app")
    folder = (environment(app).get("UPLOAD_DIR") or upload_dir(dockerfile) or "").rstrip("/")
    assert folder, "UPLOAD_DIR is set nowhere (Dockerfile ENV or the app's environment)"
    named = set((compose.get("volumes") or {}).keys())
    mounts = []
    for v in app.get("volumes") or []:
        if isinstance(v, str):
            source, _, rest = v.partition(":")
            mounts.append((source, rest.split(":")[0]))
        elif isinstance(v, dict):
            mounts.append((str(v.get("source", "")), str(v.get("target", ""))))
    assert any(src in named and dst.rstrip("/") == folder for src, dst in mounts), (
        f"Mount a named volume (declared under top-level `volumes:`) at {folder} in the app: "
        "a container's own filesystem is thrown away with the container, and the images with it"
    )
