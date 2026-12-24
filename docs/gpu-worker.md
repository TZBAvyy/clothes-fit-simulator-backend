# The GPU worker

It drapes the T-shirt with GarmentCode and the authors' Warp fork. One worker runs one job at a time.

> **Licence.** The Warp fork may be used for non-commercial research or evaluation only. Both licences are in the image under `/licenses`.

## What you need

- Linux, or Windows with WSL2, and an NVIDIA GPU
- A driver that supports CUDA 11.8 (520 or newer)
- Docker with the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
- About 25 GB of free disk space to build the image

Check that Docker can see the GPU:

```bash
docker run --rm --gpus all nvidia/cuda:11.8.0-devel-ubuntu22.04 nvidia-smi
```

## On one machine

First test the simulator alone. The first build compiles Warp and can take a long time; later builds are cached.

```bash
make gpu-smoke
```

It drapes one T-shirt on `mean_all` and prints the time, warnings and region scores. The meshes are in `smoke/`. Look at
`garment.glb` and `body.glb` together in any GLB viewer: the shirt should hang on the body with an arm in each sleeve.

Then run the tests that need a GPU. They check that a tighter shirt strains more and that a looser one stands further off:

```bash
docker run --rm --gpus all -e NVIDIA_DRIVER_CAPABILITIES=all -v "$PWD":/work -w /work -u 0 garment-fit-gpu-worker sh -c "pip install -q pytest && PYTHONPATH=/work/packages/fitcore:/work/apps/worker:/opt/GarmentCode pytest -q -p no:cacheprovider -m gpu apps/worker/tests"
```

Then start everything with the real simulator:

```bash
make up-gpu
```

`make evaluate-gpu` fills the GPU rows of `docs/evaluation.md`.

## GPU on another machine

The two machines share only Redis and file storage.

**1. Storage.** Make a bucket on any S3-compatible service. Put this in `.env` on **both** machines:

```
STORAGE_BACKEND=s3
S3_BUCKET=my-bucket
S3_ENDPOINT_URL=https://...
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_DEFAULT_REGION=us-east-1
```

The bucket holds body measurements and meshes, so keep it private.

**2. The API machine.** `docker-compose.remote-gpu.yml` opens Redis on this machine's own loopback address only:

```bash
SIMULATOR=warp docker compose -f docker-compose.yml -f docker-compose.remote-gpu.yml up -d --build --wait
```

**3. The GPU machine.** Redis has no password and can start jobs, so never open its port to a network. Use an SSH tunnel:

```bash
ssh -N -L 6379:127.0.0.1:6379 user@api-machine
```

In a second terminal, in a clone of this repository at the **same commit** as the API:

```bash
docker build -f apps/worker/Dockerfile --target gpu -t garment-fit-gpu-worker .
```

```bash
docker run -d --name gpu-worker --restart unless-stopped --init --gpus all --network host --env-file .env -e NVIDIA_DRIVER_CAPABILITIES=all -e SIMULATOR=warp -e REDIS_URL=redis://127.0.0.1:6379/0 -v warp-cache:/home/app/.cache garment-fit-gpu-worker
```

```bash
docker logs -f gpu-worker
```

If the tunnel drops, the worker restarts until it is back. A job that was running is retried.

## Settings

| Variable | Default | |
|---|---|---|
| `SIM_RESOLUTION` | 1.0 | About 10,000 garment vertices. 2.0 gives 2,500, 0.5 gives 40,000. A larger number is **coarser** |
| `SIM_TIMEOUT_SECONDS` | 900 | The simulation's process is killed after this |
| `DRAPE_TIMEOUT_SECONDS` | 1200 | Set on the API. The queue's own limit; keep it higher |
| `SIM_MAX_STEPS` | GarmentCode's limit | Fewer frames, for quick tests |
| `SIM_ALLOW_CPU` | 0 | See below |

Results are cached by the garment, body, fabric and `PIPELINE_VERSION` in `fitcore/__init__.py`. Raise that version after you change the
pattern, mannequin, simulation settings or analysis, or old results will be reused.

## Without a GPU

The Warp fork can also simulate on a CPU: one coarse drape takes about a minute on one core, and tight shirts take up to ten. That is how
the drapes in this repository were tested. It is **not** set up in the Docker image, because the fork's CPU compiler is not part
of its source. What was needed on top of a CPU-only build of the fork:

1. Copy `warp-clang.so` from the `warp-lang` 1.0.0 wheel into `warp/bin/`.
2. That library takes one more argument. In `warp/build.py`, pass `False` as the extra last argument of the `compile_cpp` call.
3. `python -m gpu_worker.smoke --cpu --resolution 2`

GarmentCode's test for cloth at rest is also wrong on a CPU: it compares a buffer with itself, so every garment looks finished at once.
`sim_runner.py` corrects that, on CPU only.

## When something fails

| Sign | Try |
|---|---|
| `gpu_unavailable` | The `nvidia-smi` check above. The container needs `--gpus all` |
| An error about EGL | `NVIDIA_DRIVER_CAPABILITIES=all`: EGL needs the graphics part of the driver |
| `simulator_mismatch` | Start the API with `SIMULATOR=warp` |
| `simulation_failed`, `simulation_timeout` | `docker compose logs gpu-worker` shows the end of the simulator's log |
| The job stays `queued` | No worker listens. Check that it runs and uses the same Redis |

## How a drape works

1. **pattern**: panels are drawn from the garment's measurements alone.
2. **body**: the mannequin is fitted. It decides where the panels start, never their size.
3. **simulation**: GarmentCode's `run_sim` in a process of its own. It has a hard time limit and is the only place that imports `warp`. GarmentCode's
   frame timer and RQ both use `SIGALRM`, so they cannot share a process.
4. **analysis**: gap, strain and score per vertex.

`run_sim` hides its own exceptions. The worker reads the failures it recorded and also checks the mesh. A garment that never closed
around the body counts as failed.
