"""db_setup 指令的參數檢查與錯誤處理；實際建立角色的測試在 test_db_roles.py。"""

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from api import db_setup
from api.db import Database, connect

_ADMIN_PASSWORD = "admin-secret-value"
_APP_PASSWORD = "app-secret-value"


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://")
    monkeypatch.setenv("PGPASSWORD", _ADMIN_PASSWORD)
    monkeypatch.setenv("APP_DB_USER", "harbor_app")
    monkeypatch.setenv("APP_DB_PASSWORD", _APP_PASSWORD)
    monkeypatch.delenv("TEST_DATABASE_NAME", raising=False)


@pytest.fixture
def no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(url: str) -> Database:
        raise AssertionError("不應連線資料庫")

    monkeypatch.setattr(db_setup, "connect", fail)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    """以 SQLite 連線與記錄呼叫的替身取代資料庫操作。"""
    recorded: list[str] = []
    database = connect(f"sqlite:///{tmp_path / 'stand-in.db'}")
    close = database.close

    def record_close() -> None:
        recorded.append("close")
        close()

    monkeypatch.setattr(database, "close", record_close)
    monkeypatch.setattr(
        database, "set_timeouts", lambda **seconds: recorded.append(f"timeouts {seconds}")
    )
    monkeypatch.setattr(db_setup, "connect", lambda url: database)
    monkeypatch.setattr(db_setup, "apply_migrations", lambda db: recorded.append("migrate"))
    monkeypatch.setattr(
        db_setup, "configure_runtime_role", lambda db, role, pw: recorded.append(f"role {role}")
    )
    monkeypatch.setattr(
        db_setup,
        "ensure_test_database",
        lambda db, name, owner: recorded.append(f"database {name} {owner}"),
    )
    yield recorded


def _output(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert _ADMIN_PASSWORD not in text
    assert _APP_PASSWORD not in text
    return text


@pytest.mark.parametrize("name", ["DATABASE_URL", "APP_DB_USER", "APP_DB_PASSWORD"])
def test_missing_variable_is_rejected_before_connecting(
    name: str,
    no_connection: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(name, "")

    assert db_setup.main() == 2
    assert name in _output(capsys)


def test_sqlite_url_is_rejected_without_creating_a_file(
    no_connection: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:///must-not-exist.db")

    assert db_setup.main() == 2
    assert "PostgreSQL" in _output(capsys)
    assert not (tmp_path / "must-not-exist.db").exists()


def test_connection_failure_prints_only_the_error_type(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(url: str) -> Database:
        raise OSError(f"連線字串 password={_ADMIN_PASSWORD}")

    monkeypatch.setattr(db_setup, "connect", fail)

    assert db_setup.main() == 2
    text = _output(capsys)
    assert "OSError" in text
    assert "password=" not in text


def test_later_errors_are_redacted_and_close_the_connection(
    calls: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(database: Database) -> None:
        raise RuntimeError(f"失敗：{_ADMIN_PASSWORD}")

    monkeypatch.setattr(db_setup, "apply_migrations", fail)

    assert db_setup.main() == 2
    assert "RuntimeError: 失敗：***" in _output(capsys)
    assert calls == ["timeouts {'lock_s': 60}", "close"]


@pytest.mark.parametrize(
    "app_password",
    [
        _APP_PASSWORD,
        # 含空白與 @：須在遮蔽含 @ 的片段之前整段取代
        "app secret @value",
        # 是管理密碼的一部分：先取代短的會讓管理密碼殘留片段
        "secret",
    ],
)
def test_role_configuration_errors_hide_both_passwords(
    app_password: str,
    calls: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(database: Database, role: str, password: str) -> None:
        raise RuntimeError(f"失敗 {password} 與 {_ADMIN_PASSWORD}")

    monkeypatch.setenv("APP_DB_PASSWORD", app_password)
    monkeypatch.setattr(db_setup, "configure_runtime_role", fail)

    assert db_setup.main() == 2
    assert "RuntimeError: 失敗 *** 與 ***\n" in _output(capsys)


@pytest.mark.parametrize(
    ("url", "environment_password"),
    [
        ("postgresql://", _ADMIN_PASSWORD),
        (f"postgresql://harbor:{_ADMIN_PASSWORD}@db/harbor", ""),
        (f"postgresql://?password={_ADMIN_PASSWORD}", "another-value"),
    ],
)
def test_reusing_the_admin_password_is_rejected_before_connecting(
    url: str,
    environment_password: str,
    no_connection: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("PGPASSWORD", environment_password)
    monkeypatch.setenv("APP_DB_PASSWORD", _ADMIN_PASSWORD)

    assert db_setup.main() == 2
    assert "不可與管理帳號的密碼相同" in _output(capsys)


@pytest.mark.parametrize("previous", [None, "old_role"])
def test_ownership_change_is_reported(
    previous: str | None,
    calls: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEST_DATABASE_NAME", "harbor_test")
    monkeypatch.setattr(db_setup, "ensure_test_database", lambda db, name, owner: previous)

    assert db_setup.main() == 0
    lines = [line for line in _output(capsys).splitlines() if "擁有者" in line]
    expected = "測試資料庫 harbor_test 的擁有者已改為 harbor_app（原為 old_role）"
    assert lines == ([] if previous is None else [expected])


def test_lock_timeout_is_explained(
    calls: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(database: Database) -> None:
        raise psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")

    monkeypatch.setattr(db_setup, "apply_migrations", fail)

    assert db_setup.main() == 2
    assert "等待資料庫鎖超過 60 秒" in _output(capsys)
    assert calls[-1] == "close"


@pytest.mark.parametrize(
    ("test_database", "extra"),
    [("", []), ("harbor_test", ["database harbor_test harbor_app"])],
)
def test_migrates_before_configuring_the_role(
    test_database: str,
    extra: list[str],
    calls: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TEST_DATABASE_NAME", test_database)

    assert db_setup.main() == 0
    assert calls == ["timeouts {'lock_s': 60}", "migrate", "role harbor_app", *extra, "close"]
    _output(capsys)
