import os
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import ModuleType

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError

TASK_DIR = Path(__file__).parent
DB_URL = "postgresql://tickets:s3cret-db-pass@db/tickets"
TOKEN = "admin-token-0123456789"


def config() -> ModuleType:
    """app.core.config, with a clear failure while Settings or get_settings is missing."""
    import app.core.config as module

    for name in ("Settings", "get_settings"):
        if not hasattr(module, name):
            pytest.fail(f"app/core/config.py has no {name} yet")
    return module


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Each test starts with no TICKETS_* variables, in an empty folder (no .env file)."""
    for key in list(os.environ):
        if key.startswith("TICKETS_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    clear = getattr(config().get_settings, "cache_clear", lambda: None)
    clear()
    yield
    clear()


@pytest.fixture
def required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TICKETS_DATABASE_URL", DB_URL)
    monkeypatch.setenv("TICKETS_ADMIN_TOKEN", TOKEN)


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


# --- the Settings class --------------------------------------------------------------------------


def test_reads_prefixed_environment_variables(
    required_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TICKETS_APP_NAME", "Tickets Prod")
    monkeypatch.setenv("TICKETS_ENVIRONMENT", "prod")
    monkeypatch.setenv("TICKETS_DEBUG", "true")
    monkeypatch.setenv("TICKETS_UPLOAD_DIR", "/srv/uploads")
    monkeypatch.setenv("TICKETS_MAX_UPLOAD_BYTES", "500000")
    monkeypatch.setenv("TICKETS_ALLOWED_ORIGINS", '["https://tickets.example.com"]')
    s = config().Settings()
    assert s.app_name == "Tickets Prod"
    assert s.environment == "prod"
    assert s.debug is True, "TICKETS_DEBUG=true must become the bool True"
    assert s.database_url == DB_URL
    assert s.upload_dir == Path("/srv/uploads"), "upload_dir is a Path"
    assert s.max_upload_bytes == 500_000, "max_upload_bytes is an int"
    assert s.allowed_origins == ["https://tickets.example.com"]


def test_defaults(required_env: None) -> None:
    s = config().Settings()
    assert s.app_name == "Tickets API"
    assert s.environment == "dev"
    assert s.debug is False
    assert s.upload_dir == Path("uploads")
    assert s.max_upload_bytes == 2_000_000
    assert s.allowed_origins == []


def test_database_url_and_admin_token_are_required(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        config().Settings()
    monkeypatch.setenv("TICKETS_DATABASE_URL", DB_URL)
    with pytest.raises(ValidationError):
        config().Settings()  # admin_token is still missing


def test_variables_without_the_prefix_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    with pytest.raises(ValidationError):
        config().Settings()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("TICKETS_ENVIRONMENT", "staging"),
        ("TICKETS_MAX_UPLOAD_BYTES", "0"),
        ("TICKETS_MAX_UPLOAD_BYTES", "lots"),
        ("TICKETS_ADMIN_TOKEN", "short"),
    ],
)
def test_bad_values_fail_at_startup(
    required_env: None, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        config().Settings()


def test_admin_token_is_a_secret(required_env: None) -> None:
    s = config().Settings()
    assert isinstance(s.admin_token, SecretStr), "admin_token must be a SecretStr"
    assert TOKEN not in str(s.admin_token) and TOKEN not in repr(s), "The token shows when printed"
    assert s.admin_token.get_secret_value() == TOKEN


def test_reads_a_dotenv_file_and_real_variables_win(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        f"TICKETS_DATABASE_URL={DB_URL}\nTICKETS_ADMIN_TOKEN={TOKEN}\nTICKETS_APP_NAME=From File\n"
        "OTHER_TOOL_SETTING=1\n"
    )
    s = config().Settings()
    assert s.database_url == DB_URL, "Read .env (env_file) in the current folder"
    assert s.app_name == "From File"
    monkeypatch.setenv("TICKETS_APP_NAME", "From Env")
    assert config().Settings().app_name == "From Env", "A real variable beats the .env file"


def test_get_settings_is_cached(required_env: None) -> None:
    module = config()
    first = module.get_settings()
    assert isinstance(first, module.Settings)
    assert hasattr(module.get_settings, "cache_clear"), "Put @lru_cache on get_settings"
    assert module.get_settings() is first, "get_settings must return the same object (lru_cache)"
    module.get_settings.cache_clear()
    assert module.get_settings() is not first


def test_app_imports_without_any_settings() -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("TICKETS_")}
    done = subprocess.run(
        [sys.executable, "-c", "import app.main"],
        cwd=TASK_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, (
        "Importing app.main failed without TICKETS_* variables. Don't create Settings() at import "
        f"time; use get_settings() in a dependency.\n{done.stderr[-800:]}"
    )


async def test_starting_the_app_checks_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import app

    try:
        async with app.router.lifespan_context(app):
            pass
    except ValidationError:
        pass
    else:
        pytest.fail(
            "The app started with no TICKETS_* variables. Call get_settings() in a lifespan, so a "
            "missing or bad value stops the server before it serves any request."
        )
    module = config()
    fake = module.Settings(database_url="sqlite://", admin_token="x" * 20)
    app.dependency_overrides[module.get_settings] = lambda: fake
    try:
        async with app.router.lifespan_context(app):
            pass  # an override reaches startup too, with no variables set
    except ValidationError:
        pytest.fail(
            "The lifespan ignores dependency_overrides[get_settings]. Call "
            "app.dependency_overrides.get(get_settings, get_settings)() there."
        )
    finally:
        app.dependency_overrides.clear()
    monkeypatch.setenv("TICKETS_DATABASE_URL", DB_URL)
    monkeypatch.setenv("TICKETS_ADMIN_TOKEN", TOKEN)
    module.get_settings.cache_clear()
    async with app.router.lifespan_context(app):
        pass


# --- the endpoints -------------------------------------------------------------------------------


async def test_info_uses_the_settings(
    required_env: None, monkeypatch: pytest.MonkeyPatch, client: AsyncClient
) -> None:
    monkeypatch.setenv("TICKETS_APP_NAME", "Tickets Test")
    monkeypatch.setenv("TICKETS_ENVIRONMENT", "test")
    monkeypatch.setenv("TICKETS_MAX_UPLOAD_BYTES", "1234")
    r = await client.get("/info")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "app_name": "Tickets Test",
        "environment": "test",
        "debug": False,
        "max_upload_bytes": 1234,
    }


async def test_info_never_leaks_secrets(required_env: None, client: AsyncClient) -> None:
    r = await client.get("/info")
    assert "s3cret-db-pass" not in r.text, "/info shows the database password"
    assert TOKEN not in r.text, "/info shows the admin token"


async def test_settings_come_from_the_dependency(client: AsyncClient) -> None:
    from app.main import app

    module = config()
    fake = module.Settings(database_url="sqlite://", admin_token="x" * 20, app_name="Overridden")
    app.dependency_overrides[module.get_settings] = lambda: fake
    r = await client.get("/info")
    assert r.status_code == 200, r.text
    assert r.json()["app_name"] == "Overridden", "Read settings with Depends(get_settings)"
    ok = await client.get("/admin/ping", headers={"X-Admin-Token": "x" * 20})
    assert ok.status_code == 200, "/admin/ping must use the token from the settings dependency"


async def test_admin_ping_checks_the_token(required_env: None, client: AsyncClient) -> None:
    missing = await client.get("/admin/ping")
    wrong = await client.get("/admin/ping", headers={"X-Admin-Token": "changeme"})
    right = await client.get("/admin/ping", headers={"X-Admin-Token": TOKEN})
    assert missing.status_code == 401, f"No token: got {missing.status_code}"
    assert wrong.status_code == 401, f"Wrong token: got {wrong.status_code}"
    assert right.status_code == 200 and right.json() == {"ok": True}, right.text
