# Plan

Order of work follows the phases in the brief. Each phase's checks run before the next one starts.

| Phase | Deliverable | Check |
|---|---|---|
| 1 Skeleton | compose, migrations, health, `fitcore` | `make up`, `make test` |
| 2 Manual + ease | manual listing, body, fit | correct ease with no Redis, worker, AI or GPU |
| 3 Jobs | queues, storage, polling, `FakeSimulator` | full flow; job run twice, failed job, killed worker |
| 4 Garment + mannequin | T-shirt pattern, box mesh, adjusted body | requested vs built within 0.5 cm / 1 cm |
| 5 Drape + analysis | Warp image, gap, strain, GLB | `make gpu-smoke`; tight = more strain, loose = more gap |
| 6 Extraction | URL and screenshot | fixtures + fake LLM; SSRF tests |
| 7 Evaluation | `make evaluate` | only measured numbers |
| 8 Docs | api, gpu-worker, README | a new person can start it |

## Decisions

- **`fitcore` has no Pydantic.** It must be numpy-only and run on 3.9 and 3.12, so it uses dataclasses and dicts. The API wraps them in Pydantic models.
- **Job messages carry ids and storage keys only.** Body measurements stay in storage (`request.json`), so they never reach Redis or the RQ logs.
- **RQ is pinned to the same 2.8.x on both sides**, because 3.x needs Python 3.10.
- **Worker outcome files.** `result.json` (written last) means complete. `error.json` means a permanent failure that must not be retried. An exception means a crash, which RQ retries at most twice.
- **Dead workers.** The API runs RQ's own abandoned-job cleanup when it polls, so a dead worker is noticed even if no other worker is running.
- **Bodies are fitted in the worker.** The mannequin meshes live there. The API checks ranges at once; achieved values appear after the `body` stage. Ease uses the requested values.
- **Identical drapes are shared.** Results are stored under a hash of garment, body, fabric, simulator and pipeline version.
- **CPU draping.** The Warp fork also runs on CPU. It is far too slow for users, but it lets the real simulator be tested without a GPU. It is off unless `SIM_ALLOW_CPU=1`.
