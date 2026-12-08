# Dora

**Loop routes that start and finish at your door, at the distance you want, on the ways you like.**
For travel on foot: running, hiking and walking. Self-hosted, on [BRouter](https://github.com/abrensch/brouter) and OpenStreetMap.

*Named after Dora the Explorer: Dora explores the map, you just run.*

Ask for *10 km of running around this park, quiet paths please* and get back a few distinct loops, each with a GPX file
for your watch, a map image and stats: how much is on paths away from cars and crowds, how many streets you cross, how
much climb, and how much of it you have never run before.

![An 8 km loop in the Bois de Vincennes](docs/screenshot.png)

*8.0 km · 59 % away from cars and crowds · 20 crossings · 65 % on waymarked trails · 25 m climb*

> 🚧 Early development: the library and the HTTP API work; hiking and walking are next. See the
> [project board](https://github.com/users/Constantin-Hentgen/projects/14).

## Why

Most route planners go from A to B. Loop generators exist, but they re-rank whatever a generic router returns. Dora
routes with **custom BRouter profiles** that prefer the right ways *while routing*, then checks every loop for the
things that ruin a run: dead-end spurs your watch would send you into, out-and-back sections, a distance that is off.

## Quick start

```sh
git clone https://github.com/Constantin-Hentgen/Dora && cd Dora
cp .env.example .env          # optional: change SEGMENTS_BBOX if you are not in France
docker compose up -d          # first start downloads the BRouter map tiles (~1.5 GB for France)
curl localhost:8000/health
curl -X POST localhost:8000/v1/loops -H 'content-type: application/json' \
  -d '{"place": "bois de vincennes", "distance_km": 10, "lang": "en"}'
```

Interactive API docs: `localhost:8000/docs`. From Python, `DoraClient("http://localhost:8000").find_loops(...)`.

As a library (`pip install dora-routes`, needs a BRouter: the compose stack, or `BROUTER_URL`):

```python
from dora_routes import find_loops_sync, to_gpx

result = find_loops_sync(start={"lat": 48.835, "lon": 2.44}, distance_km=8)
for i, loop in enumerate(result.loops, 1):
    print(loop.caption)
    open(f"loop-{i}.gpx", "wb").write(to_gpx(loop.points, f"Loop {i}"))
```

## Self-hosting

`docker compose up -d` starts three containers, and all three stay up:

| Service | What it does | Health |
|---|---|---|
| `segments` | `dora-segments --serve --every 30d`: downloads the BRouter map tiles (`rd5`) for `SEGMENTS_BBOX`, then refreshes them in place | `dora-segments --check`: every tile is on the volume (no network) |
| `brouter` | the routing engine, started once `segments` is healthy | |
| `dora` | the API on port 8000 | `/health` |

- **First start**: `segments` shows *starting* while it downloads (~1.5 GB for France), then *healthy*.
- **Segment server down**: `segments` keeps the tiles it has and retries after 1 min, 2 min… up to 1 h. It never exits
  on a failed download, so it cannot restart in a loop against a free community server.
- **Refresh**: only tiles that changed upstream are downloaded, each to a `.part` file that is then renamed.
  **BRouter does not need a restart**: its server opens the tiles for each request and closes them after it, so the
  next request reads the new file. (Read from the BRouter source, not measured on a running stack.) If BRouter
  answers `lookup version mismatch` after a refresh, its image is older than the tiles: update `BROUTER_IMAGE`.
- **`docker stop`** ends `segments` at once with exit code 0, even in the middle of a download.
- A tile that does not exist upstream (open sea) is recorded in `.dora-segments.json` next to the tiles, so the
  health check does not wait for it.

`dora-segments` without `--serve` still downloads once and exits (for cron, or with `--ok-if-present` as a one-shot
container); `--every` takes `30d`, `12h`, `90m`… with a minimum of one hour.

### In another stack (Bob integration)

To run Dora inside another compose project, such as Bob's, build both images from this repository and declare the
same three services. No wrapper script and no marker file: `--serve` keeps the container up and `--check` is the
health check.

```yaml
x-dora: &dora
  image: dora:local
  build: https://github.com/Constantin-Hentgen/Dora.git#main   # better: a release tag after v0.10.0

services:
  dora:
    <<: *dora
    environment:
      BROUTER_URL: http://brouter:17777/brouter
    depends_on:
      brouter:
        condition: service_started
    restart: unless-stopped

  brouter:
    image: dora-brouter:local
    build:
      context: https://github.com/Constantin-Hentgen/Dora.git#main
      dockerfile: brouter.Dockerfile
      args:
        BROUTER_IMAGE: ghcr.io/abrensch/brouter@sha256:fbc2a0e47e655fb20ab0005c9f5fbc60e6e45e0997092713c1b996bc7cf01711
    environment:
      MAXTHREADS: 4
      JAVA_OPTS: -Xmx1024M -Xms128M -Xmn8M -DmaxRunningTime=60 -DuseRFCMimeType=false -DusePOSTRequests=false
    volumes:
      - segments:/segments4:ro
    depends_on:
      segments:
        condition: service_healthy
    restart: unless-stopped

  segments:
    <<: *dora
    command: ["dora-segments", "--serve", "--every", "30d"]
    environment:
      SEGMENTS_BBOX: "-4.8,41.3,9.6,51.1"   # min_lon,min_lat,max_lon,max_lat
    volumes:
      - segments:/segments4
    healthcheck:   # replaces the image's own, which targets the API on :8000
      test: ["CMD", "dora-segments", "--check"]
      interval: 15s
      timeout: 10s
      retries: 3
      start_period: 1h
    restart: unless-stopped

volumes:
  segments:
```

Set the bounding box with `SEGMENTS_BBOX` rather than `--bbox`: the health check runs in the same container and reads
the same environment. Other services reach the API at `http://dora:8000` (`DoraClient("http://dora:8000")`).

## Documentation

Everything else lives in the [wiki](https://github.com/Constantin-Hentgen/Dora/wiki): configuration, self-hosting,
the API, how loops are built and scored.

## Licence

[MIT](LICENSE). Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the
[ODbL](https://opendatacommons.org/licenses/odbl/): keep the attribution on maps and GPX files you share.
