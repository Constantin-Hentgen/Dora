"""A local index of places (`dora-places`): download an OpenStreetMap extract of your region, keep only the kinds
Dora knows, and write them to a small SQLite file that `pass_by` reads. No public service is asked at request time.

Run it once, then once a month (`PLACES_EXTRACT_URL` is a `.osm.pbf` file, e.g. a region from download.geofabrik.de).
Places mapped as points or as ways (building outlines, areas) are kept; the few mapped as relations are not.
"""

from __future__ import annotations

import argparse
import logging
import math
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx

from dora_routes.config import Settings, get_settings
from dora_routes.geo import KM_PER_DEG_LAT, LatLon, haversine_km
from dora_routes.pois import KINDS, MAX_RESULTS_PER_KIND, Poi, matching_kinds

logger = logging.getLogger(__name__)

# The OSM keys used by any kind: everything else is skipped before looking at the tags.
KEYS = sorted({tag.split('"')[1] for tags in KINDS.values() for tag in tags})
Row = tuple[str, str, float, float]


def read_extract(pbf: Path) -> Iterator[Row]:
    """(kind, name, lat, lon) of every wanted place in the extract; a way is placed at the middle of its nodes."""
    import osmium  # noqa: PLC0415  (the `places` extra: only needed to build the index)

    with tempfile.TemporaryDirectory(dir=pbf.parent) as scratch:
        # Node positions go to a file, not to memory: a country does not fit in the RAM of a small server.
        processor = (
            osmium.FileProcessor(str(pbf))
            .with_locations(f"sparse_file_array,{scratch}/nodes")
            .with_filter(osmium.filter.KeyFilter(*KEYS))
        )
        for obj in processor:
            if not (obj.is_node() or obj.is_way()):
                continue
            tags = {t.k: t.v for t in obj.tags}
            kinds = matching_kinds(tags, list(KINDS))
            if not kinds:
                continue
            if obj.is_node():
                lat, lon = obj.location.lat, obj.location.lon
            else:
                points = [(n.location.lat, n.location.lon) for n in obj.nodes if n.location.valid()]
                if not points:
                    continue
                lat = sum(p[0] for p in points) / len(points)
                lon = sum(p[1] for p in points) / len(points)
            for kind in kinds:
                yield kind, tags.get("name") or tags.get("name:fr") or "", lat, lon


def write_index(rows: Iterator[Row], db: Path) -> int:
    """Write the places to `db`, replacing it only once complete, so a running Dora never reads half an index."""
    db.parent.mkdir(parents=True, exist_ok=True)
    part = db.with_name(db.name + ".part")
    part.unlink(missing_ok=True)
    with closing(sqlite3.connect(part)) as con, con:
        con.execute("CREATE TABLE places (kind TEXT, name TEXT, lat REAL, lon REAL)")
        con.executemany("INSERT INTO places VALUES (?, ?, ?, ?)", rows)
        con.execute("CREATE INDEX places_kind_lat ON places (kind, lat)")
        count = con.execute("SELECT COUNT(*) FROM places").fetchone()[0]
    if not count:
        part.unlink()
        raise ValueError("no place found in this extract: the previous index is kept")
    part.replace(db)
    return count


def query_index(db: Path, center: LatLon, radius_km: float, kinds: list[str]) -> list[Poi]:
    """Places of the wanted kinds within `radius_km`, nearest first."""
    dlat = radius_km / KM_PER_DEG_LAT
    dlon = dlat / max(0.1, math.cos(math.radians(center[0])))
    found: list[Poi] = []
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as con:
        for kind in kinds:
            rows = con.execute(
                "SELECT name, lat, lon FROM places WHERE kind = ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                (kind, center[0] - dlat, center[0] + dlat, center[1] - dlon, center[1] + dlon),
            )
            near = [Poi(kind, name, lat, lon) for name, lat, lon in rows]
            near = [p for p in near if haversine_km(center, (p.lat, p.lon)) <= radius_km]
            near.sort(key=lambda p: haversine_km(center, (p.lat, p.lon)))
            found += near[:MAX_RESULTS_PER_KIND]
    found.sort(key=lambda p: haversine_km(center, (p.lat, p.lon)))
    return found


def download(url: str, target: Path, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
    headers = {"User-Agent": settings.http_user_agent()}
    with (
        httpx.Client(headers=headers, timeout=60, follow_redirects=True, transport=transport) as http,
        http.stream("GET", url) as response,
    ):
        response.raise_for_status()
        with target.open("wb") as out:
            for chunk in response.iter_bytes(1 << 20):
                out.write(chunk)


def build(url: str, db: Path, settings: Settings) -> int:
    db.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=db.parent) as work:
        pbf = Path(work) / "extract.osm.pbf"
        logger.info("downloading %s", url)
        download(url, pbf, settings)
        logger.info("reading %d MB", pbf.stat().st_size >> 20)
        return write_index(read_extract(pbf), db)


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="dora-places", description="Build the local index of places for `pass_by`.")
    parser.add_argument(
        "--url", default=settings.places_extract_url, help=".osm.pbf of your region (PLACES_EXTRACT_URL)"
    )
    parser.add_argument("--db", type=Path, default=Path(settings.places_db), help="default: PLACES_DB")
    args = parser.parse_args(argv)
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not args.url:
        parser.error(
            "set PLACES_EXTRACT_URL (or --url) to the .osm.pbf of your region, for example "
            "https://download.geofabrik.de/europe/france/ile-de-france-latest.osm.pbf"
        )
    try:
        count = build(args.url, args.db, settings)
    except (httpx.HTTPError, OSError, RuntimeError, ValueError) as exc:
        logger.error("places index not built: %s", exc)
        return 1
    logger.info("%d places written to %s", count, args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
