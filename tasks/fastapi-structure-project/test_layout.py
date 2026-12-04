"""The layout and the import rules. These tests look at modules and imports, not at code text."""

import importlib
import json
import os
import pkgutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from fastapi import APIRouter
from pydantic import BaseModel
from pydantic_settings import BaseSettings

REQUIRED = [
    "app.main",
    "app.deps",
    "app.core.config",
    "app.core.errors",
    "app.routers.health",
    "app.routers.venues",
    "app.routers.events",
    "app.routers.images",
]
PACKAGES = ["app.core", "app.routers", "app.schemas", "app.models", "app.services"]
ROUTERS = ["health", "venues", "events", "images"]
TASK_DIR = Path(__file__).parent
FORBIDDEN_NAMES = {"environ", "getenv", "putenv", "dotenv", "load_dotenv", "dotenv_values"}


def load(name: str) -> ModuleType:
    try:
        return importlib.import_module(name)
    except ImportError as e:
        pytest.fail(f"Cannot import {name}: {e}")


def all_app_modules() -> dict[str, ModuleType]:
    """Every module inside the app package (so extra modules you add are checked too)."""
    app = load("app")
    found = {"app": app}
    for info in pkgutil.walk_packages(app.__path__, "app."):
        found[info.name] = load(info.name)
    return found


def imported_names(name: str, module: ModuleType) -> dict[str, object]:
    """The module's global names, without the sub-modules of a package (app.routers.health ...)."""
    return {
        var: value
        for var, value in vars(module).items()
        if not (isinstance(value, ModuleType) and value.__name__.startswith(f"{name}."))
    }


def defined_in(value: object) -> str:
    """The module a value comes from: a module's own name, or a function's or class's __module__."""
    if isinstance(value, ModuleType):
        return value.__name__
    return getattr(value, "__module__", None) or ""


@pytest.mark.parametrize("name", REQUIRED)
def test_required_module_exists(name: str) -> None:
    load(name)


@pytest.mark.parametrize("name", PACKAGES)
def test_package_has_modules(name: str) -> None:
    package = load(name)
    assert hasattr(package, "__path__"), f"{name} must be a folder with an __init__.py"
    inside = [m.name for m in pkgutil.iter_modules(package.__path__)]
    assert inside, f"{name} has no modules yet"


@pytest.mark.parametrize("name", ROUTERS)
def test_each_router_module_has_a_router(name: str) -> None:
    module = load(f"app.routers.{name}")
    router = getattr(module, "router", None)
    assert isinstance(router, APIRouter), f"app/routers/{name}.py needs `router = APIRouter(...)`"
    assert router.routes, f"app/routers/{name}.py has no routes"


def test_routes_live_in_routers_not_in_main() -> None:
    from fastapi.routing import APIRoute

    from app.main import create_app

    app = create_app()
    for route in app.routes:
        if isinstance(route, APIRoute):
            module = route.endpoint.__module__
            assert module.startswith("app.routers."), (
                f"{route.path} is defined in {module}; put every endpoint in a router module"
            )


def test_schemas_and_models_hold_classes() -> None:
    modules = all_app_modules()
    schemas = [
        v
        for n, m in modules.items()
        if n.startswith("app.schemas.")
        for v in vars(m).values()
        if isinstance(v, type) and issubclass(v, BaseModel) and v.__module__ == n
    ]
    assert schemas, "app/schemas/ needs your Pydantic models (request and response bodies)"
    models = [
        v
        for n, m in modules.items()
        if n.startswith("app.models.")
        for v in vars(m).values()
        if isinstance(v, type) and v.__module__ == n
    ]
    assert models, "app/models/ needs your data classes (Venue, Event)"


def test_routers_do_not_import_each_other() -> None:
    for name in ROUTERS:
        own = f"app.routers.{name}"
        module = load(own)
        for var, value in vars(module).items():
            source = defined_in(value)
            if source.startswith("app.routers.") and source != own:
                pytest.fail(
                    f"{own} uses {var!r} from {source}. Routers must not import each other: "
                    "move shared code to app/services/ or app/deps.py."
                )


def test_nothing_imports_from_main() -> None:
    for name, module in all_app_modules().items():
        if name == "app.main":
            continue
        for var, value in imported_names(name, module).items():
            assert defined_in(value) != "app.main", (
                f"{name} imports {var!r} from app.main; main.py only puts the app together"
            )


def test_services_schemas_and_models_do_not_use_routers() -> None:
    for name, module in all_app_modules().items():
        if not name.startswith(("app.services", "app.schemas", "app.models")):
            continue
        for var, value in imported_names(name, module).items():
            assert not defined_in(value).startswith("app.routers"), (
                f"{name} uses {var!r} from a router; the dependency must go the other way"
            )


def test_config_is_read_only_in_core_config() -> None:
    for name, module in all_app_modules().items():
        if name == "app.core.config":
            continue
        for var, value in imported_names(name, module).items():
            uses_env = value is os.environ or value is os.getenv or value is os.putenv
            if uses_env or var in FORBIDDEN_NAMES:
                pytest.fail(
                    f"{name} has {var!r}. Only app/core/config.py reads the environment; "
                    "everything else uses the settings."
                )


def test_only_core_config_reads_the_environment(tmp_path: Path) -> None:
    """In a fresh Python process: watch os.environ, import every app module, call the routes."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("TICKETS_")}
    env["TICKETS_UPLOAD_DIR"] = str(tmp_path / "uploads")
    try:
        done = subprocess.run(
            [sys.executable, "check_env_reads.py"],
            cwd=TASK_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("Importing the app and calling its routes took more than 60 seconds")
    assert done.returncode == 0, f"The app failed in the check process:\n{done.stderr[-1500:]}"
    others = json.loads(done.stdout.strip().splitlines()[-1])
    assert others == [], (
        f"{others} read os.environ (when imported or while the app ran). Only "
        "app/core/config.py reads the environment; everything else uses the settings."
    )


def test_only_core_config_defines_settings() -> None:
    for name, module in all_app_modules().items():
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, BaseSettings)
                and value is not BaseSettings
                and value.__module__ == name
            ):
                assert name == "app.core.config", f"{name} defines settings class {value.__name__}"
