"""示範資料載入：以手寫小批次取代模擬器，不在 pytest 中載入完整批次。"""

from dataclasses import dataclass, field
from pathlib import Path

import pytest

import api.demo
from api.db import Database, apply_migrations, connect
from api.demo import load_demo, main
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.runner import PipelineBusyError, run_landing, run_pipeline
from api.tests.factories import ais, make_batch, message, rf, table_counts

_RECEIVED = "2026-01-01T00:00:01.000Z"


def _messages(mmsi: str = "999000001") -> list[RawMessage]:
    # 偵測位置遠離 AIS 船位，確保管線產生 dark_target 事件
    return [
        message("ais", ais(mmsi=mmsi), _RECEIVED),
        message(
            "rf", rf(estimated_lat=12.0, estimated_lon=22.0, signal_strength_dbm=-70.0), _RECEIVED
        ),
    ]


@dataclass
class Generator:
    calls: list[int] = field(default_factory=list)
    messages: list[RawMessage] = field(default_factory=_messages)

    def __call__(self, seed: int, raw_dir: Path, ground_truth_dir: Path) -> None:
        self.calls.append(seed)
        raw_dir.mkdir(parents=True)
        ground_truth_dir.mkdir(parents=True)
        make_batch(raw_dir, self.messages, f"seed-{seed}.jsonl")
        (ground_truth_dir / f"seed-{seed}.json").write_text("{}\n", encoding="utf-8")


@dataclass(frozen=True)
class Targets:
    raw_dir: Path
    ground_truth_dir: Path

    @property
    def raw(self) -> Path:
        return self.raw_dir / "seed-42.jsonl"

    @property
    def truth(self) -> Path:
        return self.ground_truth_dir / "seed-42.json"


@pytest.fixture
def generator(monkeypatch: pytest.MonkeyPatch) -> Generator:
    stub = Generator()
    monkeypatch.setattr(api.demo, "write_batch", stub)
    return stub


@pytest.fixture
def targets(tmp_path: Path) -> Targets:
    return Targets(tmp_path / "raw", tmp_path / "ground_truth")


@pytest.fixture
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path / 'demo.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DEMO_SEED", "42")
    return url


def _load(database: Database, targets: Targets) -> None:
    load_demo(database, 42, targets.raw_dir, targets.ground_truth_dir)


def _main(targets: Targets) -> int:
    return main(targets.raw_dir, targets.ground_truth_dir)


def _batch(directory: Path, messages: list[RawMessage], name: str) -> RawBatch:
    directory.mkdir(exist_ok=True)
    return make_batch(directory, messages, name)


def test_empty_database_is_loaded_and_files_are_copied(
    database: Database, generator: Generator, targets: Targets
) -> None:
    _load(database, targets)

    counts = table_counts(database)
    assert counts["ingest_batches"] == 1
    assert counts["events"] > 0
    assert targets.raw.is_file()
    assert targets.truth.is_file()
    assert generator.calls == [42]


def test_second_run_changes_nothing(
    database: Database, generator: Generator, targets: Targets
) -> None:
    _load(database, targets)
    before = table_counts(database)

    _load(database, targets)

    assert table_counts(database) == before
    assert generator.calls == [42]


def test_database_with_another_batch_is_left_alone(
    database: Database, generator: Generator, targets: Targets, tmp_path: Path
) -> None:
    run_landing(database, _batch(tmp_path / "other", _messages("999000002"), "other.jsonl"))
    before = table_counts(database)

    _load(database, targets)

    assert table_counts(database) == before
    assert generator.calls == []


def test_landed_only_demo_batch_is_completed(
    database: Database, generator: Generator, targets: Targets, tmp_path: Path
) -> None:
    run_landing(database, _batch(tmp_path / "earlier", _messages(), "seed-42.jsonl"))

    _load(database, targets)

    counts = table_counts(database)
    assert counts["ingest_batches"] == 1
    assert counts["events"] > 0
    assert targets.truth.is_file()


def test_landed_only_batch_with_different_content_is_left_alone(
    database: Database, generator: Generator, targets: Targets, tmp_path: Path
) -> None:
    run_landing(database, _batch(tmp_path / "earlier", _messages("999000002"), "seed-42.jsonl"))
    before = table_counts(database)

    _load(database, targets)

    assert table_counts(database) == before
    assert generator.calls == [42]
    assert not targets.truth.exists()


def test_missing_ground_truth_is_restored_without_touching_the_database(
    database: Database, generator: Generator, targets: Targets, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load(database, targets)
    before = table_counts(database)
    runs = database.fetch_all("SELECT COUNT(*) AS total FROM pipeline_runs")
    targets.truth.unlink()
    monkeypatch.setattr(api.demo, "run_pipeline", pytest.fail)

    _load(database, targets)

    assert targets.truth.is_file()
    assert generator.calls == [42, 42]
    assert table_counts(database) == before
    assert database.fetch_all("SELECT COUNT(*) AS total FROM pipeline_runs") == runs


def test_batch_landed_during_generation_stops_the_load(
    database: Database,
    targets: Targets,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = _batch(tmp_path / "other", _messages("999000002"), "other.jsonl")
    stub = Generator()

    def generate_while_another_lands(seed: int, raw_dir: Path, ground_truth_dir: Path) -> None:
        run_landing(database, other)
        stub(seed, raw_dir, ground_truth_dir)

    monkeypatch.setattr(api.demo, "write_batch", generate_while_another_lands)

    _load(database, targets)

    assert database.fetch_all("SELECT batch_id FROM ingest_batches") == [
        {"batch_id": other.batch_id}
    ]
    assert table_counts(database)["events"] == 0


def test_unwritable_directory_still_loads_the_data(
    database_url: str,
    generator: Generator,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 以檔案當作上層目錄：即使以 root 執行也無法寫入
    blocker = tmp_path / "blocker"
    blocker.write_text("", encoding="utf-8")

    assert main(blocker / "raw", blocker / "ground_truth") == 0

    output = capsys.readouterr().out
    assert "警告" in output and "APP_UID" in output and "APP_GID" in output
    database = connect(database_url)
    try:
        assert table_counts(database)["events"] > 0
    finally:
        database.close()


@pytest.mark.parametrize("value", [None, ""])
def test_disabled_without_connecting(
    value: str | None,
    generator: Generator,
    targets: Targets,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if value is None:
        monkeypatch.delenv("DEMO_SEED", raising=False)
    else:
        monkeypatch.setenv("DEMO_SEED", value)
    monkeypatch.setattr(api.demo, "connect", pytest.fail)

    assert _main(targets) == 0
    assert "停用" in capsys.readouterr().out
    assert generator.calls == []


def test_non_integer_seed_is_rejected(
    targets: Targets, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEMO_SEED", "abc")
    monkeypatch.setattr(api.demo, "connect", pytest.fail)

    assert _main(targets) == 2
    assert "DEMO_SEED" in capsys.readouterr().err


def test_busy_pipeline_exits_cleanly(
    database_url: str,
    generator: Generator,
    targets: Targets,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def busy(*args: object) -> None:
        raise PipelineBusyError("忙碌")

    assert api.demo.run_pipeline is run_pipeline
    monkeypatch.setattr(api.demo, "run_pipeline", busy)

    assert _main(targets) == 0
    assert "正在執行中" in capsys.readouterr().out


def test_pipeline_failure_exits_with_error(
    database_url: str,
    generator: Generator,
    targets: Targets,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(*args: object) -> None:
        raise RuntimeError("壞掉了")

    monkeypatch.setattr(api.demo, "run_pipeline", broken)

    assert _main(targets) == 2
    error = capsys.readouterr().err
    assert "壞掉了" in error
    assert database_url not in error


def test_unreachable_database_does_not_leak_the_url(
    targets: Targets, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 連接埠 1 無服務監聽，連線立即遭拒
    url = "postgresql://demo:placeholder-secret@127.0.0.1:1/demo?connect_timeout=2"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DEMO_SEED", "42")

    assert _main(targets) == 2
    error = capsys.readouterr().err
    assert "無法連線" in error
    assert url not in error
    assert "placeholder-secret" not in error


def test_migrations_are_applied_before_loading(
    database_url: str, generator: Generator, targets: Targets
) -> None:
    assert _main(targets) == 0

    database = connect(database_url)
    try:
        assert apply_migrations(database) == []
        assert table_counts(database)["ingest_batches"] == 1
    finally:
        database.close()
