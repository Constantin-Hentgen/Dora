import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest

from dora_routes import segments
from dora_routes.config import FRANCE_BBOX
from dora_routes.segments import (
    STATE_FILE,
    TileStatus,
    check_segments,
    exit_code,
    parse_duration,
    record_sync,
    retry_delay,
    serve,
    sync_cycle,
    sync_segments,
    tile_name,
    tiles_for_bbox,
)

UA = "dora-routes/test"
STAMP = datetime(2026, 11, 1, 3, 0, tzinfo=UTC)


def test_tile_names_follow_brouter_convention() -> None:
    assert tile_name(-5, 45) == "W5_N45.rd5"
    assert tile_name(0, 45) == "E0_N45.rd5"
    assert tile_name(-75, -40) == "W75_S40.rd5"


def test_france_needs_nine_tiles() -> None:
    assert tiles_for_bbox(FRANCE_BBOX) == [
        "W5_N40.rd5", "E0_N40.rd5", "E5_N40.rd5",
        "W5_N45.rd5", "E0_N45.rd5", "E5_N45.rd5",
        "W5_N50.rd5", "E0_N50.rd5", "E5_N50.rd5",
    ]  # fmt: skip


def test_bbox_on_a_tile_boundary_does_not_pull_the_next_tile() -> None:
    assert tiles_for_bbox((0.0, 45.0, 5.0, 50.0)) == ["E0_N45.rd5"]
    assert tiles_for_bbox((2.2, 48.8, 2.5, 48.9)) == ["E0_N45.rd5"]  # Paris


class FakeServer:
    """Serves tiles from a dict; counts GETs to prove unchanged tiles are not downloaded again."""

    def __init__(self, tiles: dict[str, bytes], truncate: bool = False) -> None:
        self.tiles, self.truncate, self.gets = tiles, truncate, 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["user-agent"] == UA
        body = self.tiles.get(request.url.path.rsplit("/", 1)[-1])
        if body is None:
            return httpx.Response(404)
        headers = {"content-length": str(len(body)), "last-modified": format_datetime(STAMP, usegmt=True)}
        if request.method == "HEAD":
            return httpx.Response(200, headers=headers)
        self.gets += 1
        return httpx.Response(200, headers=headers, content=body[:-1] if self.truncate else body)


def run(tmp_path: Path, server: FakeServer, **kw) -> list[segments.TileResult]:
    return sync_segments(
        (0.5, 45.5, 6.0, 46.0), tmp_path, "https://seg.example/segments4/", user_agent=UA,
        transport=httpx.MockTransport(server), **kw,
    )  # fmt: skip


def test_downloads_then_skips_unchanged_tiles(tmp_path: Path) -> None:
    server = FakeServer({"E0_N45.rd5": b"abc", "E5_N45.rd5": b"defg"})
    first = run(tmp_path, server)
    assert [r.status for r in first] == [TileStatus.UPDATED, TileStatus.UPDATED]
    assert (tmp_path / "E5_N45.rd5").read_bytes() == b"defg"
    assert os.path.getmtime(tmp_path / "E0_N45.rd5") == STAMP.timestamp()
    second = run(tmp_path, server)
    assert [r.status for r in second] == [TileStatus.CURRENT, TileStatus.CURRENT] and server.gets == 2
    run(tmp_path, server, force=True)
    assert server.gets == 4


def test_sea_tile_is_missing_not_an_error(tmp_path: Path) -> None:
    results = run(tmp_path, FakeServer({"E0_N45.rd5": b"abc"}))
    assert [r.status for r in results] == [TileStatus.UPDATED, TileStatus.MISSING]
    assert exit_code(results, tmp_path, ok_if_present=False) == 0


def test_truncated_download_never_replaces_the_tile(tmp_path: Path) -> None:
    (tmp_path / "E0_N45.rd5").write_bytes(b"old")
    results = run(tmp_path, FakeServer({"E0_N45.rd5": b"newer", "E5_N45.rd5": b"x"}, truncate=True))
    assert results[0].status is TileStatus.FAILED and "truncated" in results[0].detail
    assert (tmp_path / "E0_N45.rd5").read_bytes() == b"old"
    assert not list(tmp_path.glob("*.part"))
    assert exit_code(results, tmp_path, ok_if_present=False) == 1  # cron must notice
    # The second tile has no older copy, so even container start-up mode fails.
    assert exit_code(results, tmp_path, ok_if_present=True) == 1


def test_ok_if_present_tolerates_a_failed_refresh_of_an_existing_tile(tmp_path: Path) -> None:
    (tmp_path / "E0_N45.rd5").write_bytes(b"old")
    (tmp_path / "E5_N45.rd5").write_bytes(b"old")
    results = run(tmp_path, FakeServer({"E0_N45.rd5": b"newer", "E5_N45.rd5": b"newer"}, truncate=True))
    assert exit_code(results, tmp_path, ok_if_present=True) == 0


def test_nothing_available_is_an_error(tmp_path: Path) -> None:
    results = run(tmp_path, FakeServer({}))
    assert exit_code(results, tmp_path, ok_if_present=True) == 1


def test_cli_dry_run_lists_tiles(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEGMENTS_BBOX", "2.2,48.8,2.5,48.9")
    assert segments.main(["--dry-run"]) == 0
    assert capsys.readouterr().out.strip() == "E0_N45.rd5"


# --- --check ------------------------------------------------------------------

BBOX = (0.5, 45.5, 6.0, 46.0)  # E0_N45 and E5_N45
URL = "https://seg.example/segments4/"


def cycle(tmp_path: Path, server: FakeServer) -> bool:
    return sync_cycle(BBOX, tmp_path, URL, user_agent=UA, transport=httpx.MockTransport(server))


def test_check_fails_until_every_tile_is_there(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_segments(BBOX, tmp_path / "nowhere") == 1  # not even a directory yet
    (tmp_path / "E0_N45.rd5").write_bytes(b"abc")
    assert check_segments(BBOX, tmp_path) == 1
    assert "E5_N45.rd5" in capsys.readouterr().err
    (tmp_path / "E5_N45.rd5").write_bytes(b"defg")
    assert check_segments(BBOX, tmp_path) == 0


def test_check_accepts_a_tile_the_last_sync_found_missing_upstream(tmp_path: Path) -> None:
    record_sync(tmp_path, run(tmp_path, FakeServer({"E0_N45.rd5": b"abc"})))
    assert json.loads((tmp_path / STATE_FILE).read_text())["missing"] == ["E5_N45.rd5"]
    assert check_segments(BBOX, tmp_path) == 0
    assert not list(tmp_path.glob("*.part"))
    # The tile appears upstream later: it is downloaded and no longer excused.
    record_sync(tmp_path, run(tmp_path, FakeServer({"E0_N45.rd5": b"abc", "E5_N45.rd5": b"defg"})))
    assert json.loads((tmp_path / STATE_FILE).read_text())["missing"] == []
    (tmp_path / "E5_N45.rd5").unlink()
    assert check_segments(BBOX, tmp_path) == 1


def test_check_fails_when_no_tile_exists_at_all(tmp_path: Path) -> None:
    record_sync(tmp_path, run(tmp_path, FakeServer({})))  # wrong bounding box or base URL: everything is "missing"
    assert check_segments(BBOX, tmp_path) == 1


def test_a_failed_tile_keeps_what_was_known_and_a_broken_state_file_is_ignored(tmp_path: Path) -> None:
    record_sync(tmp_path, run(tmp_path, FakeServer({"E0_N45.rd5": b"abc"})))
    failing = run(tmp_path, FakeServer({"E0_N45.rd5": b"abc", "E5_N45.rd5": b"defg"}, truncate=True), force=True)
    assert [r.status for r in failing] == [TileStatus.FAILED, TileStatus.FAILED]
    record_sync(tmp_path, failing)
    assert check_segments(BBOX, tmp_path) == 0
    (tmp_path / STATE_FILE).write_text("{not json")
    assert check_segments(BBOX, tmp_path) == 1


def test_cli_check_uses_no_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("--check must not open an HTTP client")

    monkeypatch.setattr(httpx, "Client", no_network)
    monkeypatch.setenv("SEGMENTS_BBOX", "2.2,48.8,2.5,48.9")
    assert segments.main(["--check", "--dir", str(tmp_path)]) == 1
    (tmp_path / "E0_N45.rd5").write_bytes(b"abc")
    assert segments.main(["--check", "--dir", str(tmp_path)]) == 0


# --- --serve ------------------------------------------------------------------


class Sleeper:
    """Stands in for `sleep`: records the delays, runs a step between two syncs, then sends the signal."""

    def __init__(self, *steps, stop: signal.Signals = signal.SIGTERM) -> None:
        self.delays: list[float | None] = []
        self.steps, self.stop = list(steps), stop

    def __call__(self, seconds: float | None) -> None:
        self.delays.append(seconds)
        if not self.steps:
            signal.raise_signal(self.stop)
            raise AssertionError("the signal should have interrupted the sleep")
        self.steps.pop(0)()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_serve_syncs_then_stops_on_a_signal_with_exit_code_0(tmp_path: Path, sig: signal.Signals) -> None:
    server = FakeServer({"E0_N45.rd5": b"abc", "E5_N45.rd5": b"defg"})
    sleeper = Sleeper(stop=sig)
    before = signal.getsignal(sig)
    assert serve(lambda: cycle(tmp_path, server), every=None, sleep=sleeper) == 0
    assert sleeper.delays == [None]  # no --every: one sync, then wait for the signal
    assert check_segments(BBOX, tmp_path) == 0
    assert signal.getsignal(sig) is before


def test_serve_retries_a_failed_sync_with_a_growing_bounded_delay(tmp_path: Path) -> None:
    server = FakeServer({"E0_N45.rd5": b"abc", "E5_N45.rd5": b"defg"}, truncate=True)

    def repair() -> None:
        server.truncate = False

    def still_down() -> None:
        assert check_segments(BBOX, tmp_path) == 1  # running, but not healthy

    sleeper = Sleeper(still_down, still_down, repair)
    assert serve(lambda: cycle(tmp_path, server), every=86400.0, sleep=sleeper) == 0
    assert sleeper.delays == [60.0, 120.0, 240.0, 86400.0]
    assert check_segments(BBOX, tmp_path) == 0
    assert [retry_delay(n) for n in (0, 1, 5, 6, 500)] == [60.0, 120.0, 1920.0, 3600.0, 3600.0]


def test_the_retry_delay_starts_again_after_a_success() -> None:
    outcomes = iter([False, False, True, False])
    sleeper = Sleeper(*[lambda: None] * 3)
    assert serve(lambda: next(outcomes), every=7200.0, sleep=sleeper) == 0
    assert sleeper.delays == [60.0, 120.0, 7200.0, 60.0]


def test_serve_refreshes_in_place_every_interval(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    server = FakeServer({"E0_N45.rd5": b"abc", "E5_N45.rd5": b"defg"})

    def new_upstream_build() -> None:
        server.tiles["E0_N45.rd5"] = b"rebuilt"

    sleeper = Sleeper(lambda: None, new_upstream_build)
    with caplog.at_level("INFO", logger="dora_routes.segments"):
        assert serve(lambda: cycle(tmp_path, server), every=3600.0, sleep=sleeper) == 0
    assert sleeper.delays == [3600.0] * 3
    assert (tmp_path / "E0_N45.rd5").read_bytes() == b"rebuilt"
    assert server.gets == 3  # two at start, nothing on the second sync, one tile on the third
    replaced = [r.getMessage() for r in caplog.records if "replaced" in r.getMessage()]
    assert len(replaced) == 1 and "E0_N45.rd5" in replaced[0] and "no restart" in replaced[0]


def test_serve_survives_an_unwritable_directory(tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(b"")
    sleeper = Sleeper()
    assert serve(lambda: cycle(tmp_path / "file" / "tiles", FakeServer({})), every=None, sleep=sleeper) == 0
    assert sleeper.delays == [60.0]


def test_a_signal_during_a_download_leaves_no_partial_file(tmp_path: Path) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            signal.raise_signal(signal.SIGTERM)
        return httpx.Response(200, headers={"content-length": "3"}, content=b"abc")

    def no_sleep(_seconds: float | None) -> None:
        raise AssertionError("stopped before the first sleep")

    assert serve(lambda: cycle(tmp_path, server), every=None, sleep=no_sleep) == 0
    assert not list(tmp_path.glob("*.rd5*"))


def test_the_real_process_exits_0_at_once_on_sigterm(tmp_path: Path) -> None:
    """No injected sleep here: the real handler must interrupt the real `time.sleep` (base URL on a closed port)."""
    env = {**os.environ, "SEGMENTS_BBOX": "2.2,48.8,2.5,48.9", "PYTHONUNBUFFERED": "1"}
    command = [sys.executable, "-m", "dora_routes.segments", "--serve", "--dir", str(tmp_path)]
    command += ["--base-url", "http://127.0.0.1:9/"]
    with subprocess.Popen(command, env=env, stderr=subprocess.PIPE, text=True) as process:
        assert process.stderr is not None
        for line in process.stderr:
            if "retry in 60 s" in line:
                break
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
    assert time.monotonic() - started < 5


# --- flags --------------------------------------------------------------------


def test_every_accepts_durations_of_at_least_an_hour() -> None:
    assert parse_duration("30d") == 30 * 86400
    assert parse_duration("12h") == 12 * 3600
    assert parse_duration("90m") == 5400
    assert parse_duration("1w") == 7 * 86400
    for bad in ("", "30", "d", "1.5h", "-2h", "3 days", "10m", "0d"):
        with pytest.raises(segments.argparse.ArgumentTypeError):
            parse_duration(bad)


@pytest.mark.parametrize(
    "argv",
    [
        ["--every", "30d"],
        ["--serve", "--every", "soon"],
        ["--serve", "--every", "5m"],
        ["--serve", "--dry-run"],
        ["--serve", "--force"],
        ["--check", "--serve"],
        ["--check", "--force"],
        ["--check", "--dry-run"],
        ["--check", "--ok-if-present"],
        ["--check", "--serve", "--every", "30d"],
    ],
)
def test_cli_rejects_invalid_flag_combinations(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def no_sync(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("nothing may be downloaded")

    monkeypatch.setattr(segments, "sync_segments", no_sync)
    with pytest.raises(SystemExit) as exit_info:
        segments.main(argv)
    assert exit_info.value.code == 2


def test_cli_serve_passes_the_interval_and_keeps_ok_if_present_working(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_serve(sync: object, *, every: float | None) -> int:
        seen["every"] = every
        return 0

    monkeypatch.setattr(segments, "serve", fake_serve)
    assert segments.main(["--serve", "--ok-if-present", "--every", "30d"]) == 0  # the old flag is accepted, and moot
    assert seen == {"every": 30 * 86400.0}
    assert segments.main(["--serve"]) == 0
    assert seen == {"every": None}
