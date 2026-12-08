"""Download or update the BRouter `rd5` segment files covering a bounding box.

BRouter splits the planet into 5°×5° tiles named after their south-west corner (`E0_N45.rd5` covers lon 0–5°E,
lat 45–50°N). The public segment server rebuilds them roughly weekly from OpenStreetMap; refreshing monthly is plenty
for loop routing.

Designed for cron:

- only tiles that changed upstream are fetched (same size and `Last-Modified` → skipped), so a monthly run costs a
  few HEAD requests when nothing moved;
- each file is written to `<name>.part` and atomically renamed, so a running BRouter never opens a half-written tile;
- downloads are sequential with a generic User-Agent: no bursts on a free community server;
- the exit code is non-zero when a tile could not be refreshed, so cron mails you.

For containers, `--serve` does the same and then stays up (optionally refreshing with `--every 30d`), and `--check`
is its health check: it reads the directory and the state file written by the last sync, never the network.

BRouter and replaced tiles: its HTTP server builds a new `RoutingEngine` for each request, which opens the tiles it
needs and closes them when the request ends (`RouteServer` → `RoutingEngine` → `NodesCache.close()`); nothing is cached
between requests. A tile replaced by rename is therefore used by the next request, and a request in flight keeps
reading the old file: no restart is needed. This comes from reading the BRouter source, not from a live test. What a
restart cannot fix is a tile built with a newer lookup table than the BRouter image knows ("lookup version mismatch"):
that needs a newer BRouter image.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import signal
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from pathlib import Path

import httpx

from dora_routes.config import get_settings

logger = logging.getLogger(__name__)

TILE_DEG = 5
CHUNK_BYTES = 1 << 20
# Tiles are 50–400 MB: generous read timeout, but fail fast if the server is unreachable.
DOWNLOAD_TIMEOUT = httpx.Timeout(60.0, connect=15.0)
# What the last sync learned, next to the tiles. BRouter only opens `*.rd5`.
STATE_FILE = ".dora-segments.json"
# `--serve`: a failed sync is retried after 1 min, 2 min, 4 min… up to 1 h. Never faster: the server is free.
RETRY_FIRST_S = 60.0
RETRY_MAX_S = 3600.0
MIN_EVERY_S = 3600.0
DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

BBox = tuple[float, float, float, float]


class TileStatus(StrEnum):
    UPDATED = "updated"
    CURRENT = "current"
    MISSING = "missing"  # no such tile upstream: open sea, nothing to route on
    FAILED = "failed"
    PLANNED = "planned"  # dry run


@dataclass(frozen=True)
class TileResult:
    name: str
    status: TileStatus
    detail: str = ""
    replaced: bool = False  # an older copy was there: BRouter may have been using it


def tile_name(lon: int, lat: int) -> str:
    """`(-5, 45)` → `"W5_N45.rd5"`: BRouter's name for the tile whose south-west corner is (lon, lat)."""
    return f"{'W' if lon < 0 else 'E'}{abs(lon)}_{'S' if lat < 0 else 'N'}{abs(lat)}.rd5"


def tiles_for_bbox(bbox: BBox) -> list[str]:
    """Names of the tiles covering `bbox` (min_lon, min_lat, max_lon, max_lat), west to east then south to north.

    A box edge lying exactly on a tile boundary does not pull in the next tile (`ceil` on the upper bound)."""
    min_lon, min_lat, max_lon, max_lat = bbox
    lons = range(math.floor(min_lon / TILE_DEG) * TILE_DEG, math.ceil(max_lon / TILE_DEG) * TILE_DEG, TILE_DEG)
    lats = range(math.floor(min_lat / TILE_DEG) * TILE_DEG, math.ceil(max_lat / TILE_DEG) * TILE_DEG, TILE_DEG)
    return [tile_name(lon, lat) for lat in lats for lon in lons]


def _remote_mtime(response: httpx.Response) -> float | None:
    value = response.headers.get("last-modified")
    try:
        return parsedate_to_datetime(value).timestamp() if value else None
    except (TypeError, ValueError):
        return None


def sync_tile(client: httpx.Client, base_url: str, name: str, dest: Path, *, force: bool = False) -> TileResult:
    """Bring `dest/name` up to date with the server. Never leaves a partial file under the final name."""
    url = base_url.rstrip("/") + "/" + name
    path = dest / name
    try:
        head = client.head(url)
        if head.status_code == httpx.codes.NOT_FOUND:
            return TileResult(name, TileStatus.MISSING)
        head.raise_for_status()
        size = int(head.headers.get("content-length", -1))
        mtime = _remote_mtime(head)
        if not force and path.exists() and mtime is not None:
            stat = path.stat()
            if stat.st_size == size and abs(stat.st_mtime - mtime) < 1:
                return TileResult(name, TileStatus.CURRENT)
        replaced = path.exists()
        part = path.with_name(name + ".part")
        try:
            with client.stream("GET", url) as response, part.open("wb") as out:
                response.raise_for_status()
                for chunk in response.iter_bytes(CHUNK_BYTES):
                    out.write(chunk)
            got = part.stat().st_size
            if size >= 0 and got != size:
                raise OSError(f"truncated download: {got} of {size} bytes")
            if mtime is not None:  # remember the upstream date: next run compares against it
                os.utime(part, (mtime, mtime))
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
    except (httpx.HTTPError, OSError) as exc:
        return TileResult(name, TileStatus.FAILED, str(exc))
    return TileResult(name, TileStatus.UPDATED, f"{size / 1e6:.0f} MB" if size >= 0 else "", replaced)


def sync_segments(
    bbox: BBox,
    dest: Path,
    base_url: str,
    *,
    user_agent: str,
    force: bool = False,
    dry_run: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> list[TileResult]:
    """Sync every tile of `bbox` into `dest`, one at a time."""
    names = tiles_for_bbox(bbox)
    if dry_run:
        return [TileResult(name, TileStatus.PLANNED) for name in names]
    dest.mkdir(parents=True, exist_ok=True)
    results = []
    with httpx.Client(
        headers={"User-Agent": user_agent}, timeout=DOWNLOAD_TIMEOUT, follow_redirects=True, transport=transport
    ) as client:
        for name in names:
            result = sync_tile(client, base_url, name, dest, force=force)
            log = logger.warning if result.status is TileStatus.FAILED else logger.info
            log("%s: %s %s", result.name, result.status, result.detail)
            results.append(result)
    return results


def read_missing(dest: Path) -> set[str]:
    """Tiles the last syncs found absent upstream (open sea). Empty when there is no readable state file."""
    try:
        state = json.loads((dest / STATE_FILE).read_text(encoding="utf-8"))
        return {name for name in state["missing"] if isinstance(name, str)}
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def record_sync(dest: Path, results: Sequence[TileResult]) -> None:
    """Remember which tiles do not exist upstream, so that `--check` does not wait for them forever.

    A failed tile keeps what was known about it; the file is replaced atomically, like the tiles."""
    missing = read_missing(dest)
    for result in results:
        if result.status is TileStatus.MISSING:
            missing.add(result.name)
        elif result.status in (TileStatus.UPDATED, TileStatus.CURRENT):
            missing.discard(result.name)
    state = {"synced_at": datetime.now(UTC).isoformat(timespec="seconds"), "missing": sorted(missing)}
    part = dest / (STATE_FILE + ".part")
    part.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    part.replace(dest / STATE_FILE)


def absent_tiles(bbox: BBox, dest: Path) -> list[str]:
    """Tiles of `bbox` that are neither in `dest` nor known to be absent upstream. No network."""
    missing = read_missing(dest)
    return [name for name in tiles_for_bbox(bbox) if name not in missing and not (dest / name).is_file()]


def check_segments(bbox: BBox, dest: Path) -> int:
    """Exit code of `--check`: 0 when BRouter can route on `bbox` with what is in `dest`."""
    absent = absent_tiles(bbox, dest)
    if absent:
        print(f"not ready: {len(absent)} tile(s) not in {dest}: {' '.join(absent)}", file=sys.stderr)
        return 1
    if not any((dest / name).is_file() for name in tiles_for_bbox(bbox)):
        print(f"not ready: no segment file in {dest}", file=sys.stderr)
        return 1
    return 0


def sync_and_record(
    bbox: BBox,
    dest: Path,
    base_url: str,
    *,
    user_agent: str,
    force: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> list[TileResult]:
    """One full sync: download what changed, write the state file, log a summary."""
    results = sync_segments(bbox, dest, base_url, user_agent=user_agent, force=force, transport=transport)
    record_sync(dest, results)
    counts = {s: sum(r.status is s for r in results) for s in TileStatus}
    logger.info("segments: %s", ", ".join(f"{n} {s}" for s, n in counts.items() if n))
    replaced = [r.name for r in results if r.replaced]
    if replaced:
        logger.info(
            "%d tile(s) replaced (%s): BRouter opens tiles for each request, so it uses them from the next request "
            'on, with no restart. If it then answers "lookup version mismatch", its image is older than the tiles: '
            "update the BRouter image.",
            len(replaced),
            " ".join(replaced),
        )
    return results


def sync_cycle(
    bbox: BBox, dest: Path, base_url: str, *, user_agent: str, transport: httpx.BaseTransport | None = None
) -> bool:
    """One sync of `--serve`. True when no tile failed; an unwritable directory counts as a failure, not a crash."""
    try:
        results = sync_and_record(bbox, dest, base_url, user_agent=user_agent, transport=transport)
    except OSError as exc:
        logger.warning("sync failed: %s", exc)
        return False
    if not any((dest / r.name).exists() for r in results):
        logger.error("no segment file available in %s: check the bounding box and the base URL", dest)
    return not any(r.status is TileStatus.FAILED for r in results)


def retry_delay(failures: int) -> float:
    """Seconds to wait after the `failures`-th failed sync in a row (0-based): doubles, then stays at the cap."""
    return min(RETRY_FIRST_S * 2 ** min(failures, 16), RETRY_MAX_S)


class ServeStop(BaseException):
    """SIGTERM or SIGINT. Not an `Exception`: it must go through `sync_tile`, which then removes its `.part`."""


def _raise_stop(signum: int, _frame: object) -> None:
    raise ServeStop(signal.Signals(signum).name)


@contextmanager
def stop_on_signals() -> Iterator[None]:
    """Turn SIGTERM and SIGINT into `ServeStop`, raised wherever the main thread is: a sleep or a download.

    A process that runs as PID 1 in a container ignores SIGTERM unless it installs a handler."""
    previous = {sig: signal.signal(sig, _raise_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _sleep(seconds: float | None) -> None:
    """`None` sleeps until a signal arrives."""
    while seconds is None:
        time.sleep(3600)
    time.sleep(seconds)


def serve(sync: Callable[[], bool], *, every: float | None, sleep: Callable[[float | None], None] = _sleep) -> int:
    """Run `sync` now, then again every `every` seconds (never when `None`), until SIGTERM or SIGINT: exit code 0.

    A failed sync does not end the process: a container that restarts in a loop would hammer the segment server.
    It is retried after `retry_delay`, while `--check` keeps reporting what is on disk."""
    failures = 0
    try:
        with stop_on_signals():
            while True:
                if sync():
                    failures, delay = 0, every
                    logger.info("next refresh %s", f"in {delay:.0f} s" if delay else "at the next start")
                else:
                    delay = retry_delay(failures)
                    failures += 1
                    logger.warning("sync incomplete (%d in a row): retry in %.0f s", failures, delay)
                sleep(delay)
    except ServeStop as stop:
        logger.info("%s received: stopping", stop)
        return 0


def exit_code(results: Sequence[TileResult], dest: Path, *, ok_if_present: bool) -> int:
    """0 when every tile is fresh. With `ok_if_present`, a failed refresh is tolerated when an older copy exists:
    that lets `docker compose up` start BRouter even if the segment server is briefly down."""
    if not any((dest / r.name).exists() for r in results):
        logger.error("no segment file available in %s: check the bounding box and the base URL", dest)
        return 1
    failed = [r for r in results if r.status is TileStatus.FAILED]
    if ok_if_present:
        failed = [r for r in failed if not (dest / r.name).exists()]
    return 1 if failed else 0


def _parse_bbox(text: str) -> BBox:
    parts = [float(p) for p in text.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("expected min_lon,min_lat,max_lon,max_lat")
    return parts[0], parts[1], parts[2], parts[3]


def parse_duration(text: str) -> float:
    """`"30d"`, `"12h"`, `"90m"` → seconds. At least one hour: the segment server is rebuilt weekly."""
    match = re.fullmatch(r"(\d+)([smhdw])", text.strip().lower())
    if not match:
        raise argparse.ArgumentTypeError("expected a number and a unit, like 30d, 12h or 90m (units: s, m, h, d, w)")
    seconds = float(int(match[1]) * DURATION_UNITS[match[2]])
    if seconds < MIN_EVERY_S:
        raise argparse.ArgumentTypeError("at least 1h: the segment server is free and rebuilt about weekly")
    return seconds


def _invalid_flags(args: argparse.Namespace) -> str | None:
    if args.every is not None and not args.serve:
        return "--every needs --serve"
    if args.check and (args.serve or args.force or args.dry_run or args.ok_if_present):
        return "--check only reads the directory: it cannot be combined with another mode"
    if args.serve and args.dry_run:
        return "--serve cannot be combined with --dry-run"
    if args.serve and args.force:
        return "--serve cannot be combined with --force: every start would download everything again"
    return None


def main(argv: Sequence[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="dora-segments", description="Download or update BRouter rd5 segment files for a bounding box."
    )
    parser.add_argument(
        "--bbox",
        type=_parse_bbox,
        default=settings.segments_bbox,
        help="min_lon,min_lat,max_lon,max_lat (default: SEGMENTS_BBOX, mainland France + Corsica)",
    )
    parser.add_argument("--dir", type=Path, default=Path(settings.segments_dir), help="default: SEGMENTS_DIR")
    parser.add_argument("--base-url", default=settings.segments_base_url, help="default: SEGMENTS_BASE_URL")
    parser.add_argument("--force", action="store_true", help="download even when the local copy looks current")
    parser.add_argument("--dry-run", action="store_true", help="list the tiles, download nothing")
    parser.add_argument(
        "--ok-if-present",
        action="store_true",
        help="exit 0 when a refresh fails but an older copy of the tile exists (one-shot container; moot with --serve)",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="sync, then keep running until SIGTERM (for containers); a failed sync is retried, not fatal",
    )
    parser.add_argument(
        "--every",
        type=parse_duration,
        metavar="DURATION",
        help="with --serve: refresh at this interval, e.g. 30d or 12h (default: only at start)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 0 when every tile of the bounding box is there (no network: for a Docker healthcheck)",
    )
    args = parser.parse_args(argv)
    if (invalid := _invalid_flags(args)) is not None:
        parser.error(invalid)
    if args.check:
        return check_segments(args.bbox, args.dir)
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.dry_run:
        print("\n".join(tiles_for_bbox(args.bbox)))
        return 0
    user_agent = settings.http_user_agent()
    if args.serve:
        return serve(lambda: sync_cycle(args.bbox, args.dir, args.base_url, user_agent=user_agent), every=args.every)
    results = sync_and_record(args.bbox, args.dir, args.base_url, user_agent=user_agent, force=args.force)
    return exit_code(results, args.dir, ok_if_present=args.ok_if_present)


if __name__ == "__main__":
    sys.exit(main())
