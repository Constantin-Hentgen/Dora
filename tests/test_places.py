"""The local index of places: read an OpenStreetMap extract, query it, use it instead of Overpass."""

from pathlib import Path

import httpx
import pytest
from helpers import FakeBRouter

from dora_routes import find_loops_sync
from dora_routes.config import Settings
from dora_routes.geo import offset
from dora_routes.places import main, query_index, read_extract, write_index

START = (48.644, 1.833)
NEAR = offset(*START, 2.0, 100)
FAR = offset(*START, 30.0, 100)


def extract(tmp_path: Path) -> Path:
    """A tiny extract: a viewpoint, a supermarket mapped as a building, a far shop and a bench."""
    lat, lon = NEAR
    corners = "".join(
        f'<node id="{i}" lat="{lat + dy}" lon="{lon + dx}"/>'
        for i, (dy, dx) in enumerate([(0, 0), (0.001, 0), (0.001, 0.001), (0, 0.001)], start=10)
    )
    xml = f"""<?xml version="1.0"?><osm version="0.6">
    <node id="1" lat="{lat}" lon="{lon}"><tag k="tourism" v="viewpoint"/><tag k="name" v="Belvédère"/></node>
    <node id="2" lat="{FAR[0]}" lon="{FAR[1]}"><tag k="shop" v="convenience"/></node>
    <node id="3" lat="{lat}" lon="{lon}"><tag k="amenity" v="bench"/></node>
    {corners}
    <way id="20"><nd ref="10"/><nd ref="11"/><nd ref="12"/><nd ref="13"/><nd ref="10"/>
      <tag k="shop" v="supermarket"/><tag k="name" v="Super"/></way>
    </osm>"""
    path = tmp_path / "tiny.osm"
    path.write_text(xml, encoding="utf-8")
    return path


def index(tmp_path: Path) -> Path:
    db = tmp_path / "places.sqlite"
    write_index(read_extract(extract(tmp_path)), db)
    return db


def test_reads_points_and_buildings(tmp_path: Path) -> None:
    rows = list(read_extract(extract(tmp_path)))
    assert sorted((kind, name) for kind, name, *__ in rows) == [
        ("grocery", ""),
        ("grocery", "Super"),
        ("supermarket", "Super"),
        ("viewpoint", "Belvédère"),
    ]


def test_query_by_kind_and_distance(tmp_path: Path) -> None:
    db = index(tmp_path)
    assert [p.name for p in query_index(db, START, 5, ["grocery"])] == ["Super"]  # the far shop is out
    assert len(query_index(db, START, 40, ["grocery"])) == 2
    assert query_index(db, START, 5, ["peak"]) == []


def test_empty_extract_keeps_the_previous_index(tmp_path: Path) -> None:
    db = index(tmp_path)
    with pytest.raises(ValueError, match="no place found"):
        write_index(iter([]), db)
    assert query_index(db, START, 5, ["viewpoint"])


def run(settings: Settings, overpass_status: int = 500):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "overpass-api.de":
            calls.append(request)
            return httpx.Response(overpass_status, text="busy")
        return FakeBRouter()(request)

    result = find_loops_sync(
        start={"lat": START[0], "lon": START[1]}, distance_km=8, activity="hiking", pass_by=["viewpoint"],
        transport=httpx.MockTransport(handler), settings=settings,
    )  # fmt: skip
    return result, calls


def test_the_local_index_replaces_overpass(tmp_path: Path) -> None:
    result, calls = run(Settings(places_db=str(index(tmp_path))))
    assert not calls and not result.places_unavailable
    assert result.loops[0].passes[0].name == "Belvédère"


def test_says_when_places_could_not_be_looked_up(tmp_path: Path) -> None:
    result, calls = run(Settings(places_db=str(tmp_path / "missing.sqlite")))
    assert calls and result.places_unavailable and result.loops


def test_command_needs_a_region(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PLACES_EXTRACT_URL", raising=False)
    with pytest.raises(SystemExit):
        main([])
    assert "PLACES_EXTRACT_URL" in capsys.readouterr().err
