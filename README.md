# clothes-fit-simulator-backend

Estimates how a garment from an online listing fits a person. It reads the garment's real measurements, builds a T-shirt pattern
from them, drapes it on a mannequin with the user's measurements, and returns numbers and a heatmap of where it is tight or loose.

The garment is always built from the **listing's** measurements, never from the user's body.

This is a final-year university project: a FastAPI service and a separate GPU worker. The frontend lives elsewhere and uses the
OpenAPI schema.

## Start

You need Docker with Compose, and `make`. No GPU and no API key.

```bash
make up-fake
```

Open http://localhost:8000/docs. This runs everything with a **fake** drape worker: ease is real, but every drape is the same saved
example, marked `is_simulated: false`.

Try it:

```bash
curl -s localhost:8000/v1/listings/manual -H 'content-type: application/json' -d '{"garment_type":"tshirt","sizes":{"M":{"pit_to_pit_cm":52,"length_cm":72,"shoulder_width_cm":45,"sleeve_length_cm":21}}}'
```

```bash
curl -s localhost:8000/v1/bodies -H 'content-type: application/json' -d '{"preset_id":"neutral_average","chest_circ_cm":97}'
```

Then send both ids to `POST /v1/fits`. [docs/api.md](docs/api.md) shows the whole flow.

| Command | |
|---|---|
| `make up` | API, extraction worker and Redis. Fits return ease; drapes wait for a worker |
| `make up-fake` | The same plus the fake drape worker |
| `make up-gpu` | The same plus real draping. Needs an NVIDIA GPU: [docs/gpu-worker.md](docs/gpu-worker.md) |
| `make down` | Stop. The data stays in Docker volumes |
| `make test` | Lint and all tests that need no GPU and no key |
| `make gpu-smoke` | Drape one T-shirt and report time, failures and scores |
| `make evaluate` | Write [docs/evaluation.md](docs/evaluation.md) and its CSV files |

## Settings

Copy `.env.example` to `.env`. It lists every setting; all are optional.

To read size charts from **images**, set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`. The default fake client returns sample data
that says so in its title. HTML tables and manual entry never need AI.

## How it is built

```
React ─► API (FastAPI) ─► SQLite
          │        └────► file storage (local volume or S3)
          └─► Redis + RQ ─► extraction worker (API image)      ─► file storage
                         └► GPU worker (GarmentCode + Warp)     ─► file storage
```

| Folder | |
|---|---|
| `apps/api` | API, database, listing extraction. Python 3.12 |
| `apps/worker` | Garment pattern, mannequin, simulation, analysis. Python 3.9 |
| `packages/fitcore` | Shared by both: measurements, units, ease, job messages, storage |
| `eval` | Labelled listings and evaluation scripts |

Only the API writes to the database. Workers write files, and `result.json` last, so its presence means that a job is complete.

**Another garment type** needs a schema class in `packages/fitcore/fitcore/garments.py`, a pattern class in `apps/worker/garments/`, its entry in
both registries, and its default stretch in `ease_thresholds.json`.

## Developing without Docker

With [uv](https://docs.astral.sh/uv/) and `redis-server` installed:

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv -e packages/fitcore -e apps/api pytest httpx httpx2 "moto[s3]" ruff==0.17.8
```

```bash
.venv/bin/ruff check . && .venv/bin/pytest packages/fitcore apps/api
```

Tests marked `gpu`, `cpu_sim` and `live` are skipped unless you ask for them. The live test calls the real AI provider and costs money:

```bash
ANTHROPIC_API_KEY=... .venv/bin/pytest -m live apps/api
```

## Limits

- **T-shirts only**, with short or long sleeves. A sleeve much longer than the arm bunches up at the hand, and friction there leaves the
  shirt looking slightly tighter than it is: at the chest, 1.5% strain against 0.7% for the same shirt with short sleeves.
- **Not validated.** The thresholds for ease and for the heatmap are guesses, kept in `ease_thresholds.json` and `analysis.json`.
- **Strain is relative.** The simulated fabric is one default material, whatever the listing says. Fabric only changes the ease labels.
- **No accounts.** Whoever knows an id can read and delete its data. Do not put this on the open internet with real users' measurements.
- Rate limits are kept in memory, per client address, for one API process.

## Licences

**Draping is for non-commercial use only.** The
[Warp fork](https://github.com/maria-korosteleva/NvidiaWarp-GarmentCode) that it needs is licensed by NVIDIA for research or evaluation. It is
built only into the `gpu` image, where its licence is in `/licenses`, and it is used only behind the `Simulator` interface. Commercial use
would need a different simulator.

Patterns, meshing and the mean bodies come from [GarmentCode](https://github.com/maria-korosteleva/GarmentCode). No SMPL model files are used
or included.
