.DEFAULT_GOAL := help
.PHONY: help up up-fake up-gpu down logs test lint gpu-smoke evaluate evaluate-gpu images-test

API_IMAGE = garment-fit-api-test
WORKER_IMAGE = garment-fit-worker-test
GPU_IMAGE = garment-fit-gpu-worker
RUN = docker run --rm --user $(shell id -u):$(shell id -g) -e HOME=/tmp -v "$(CURDIR)":/work -w /work
GPU = --gpus all -e NVIDIA_DRIVER_CAPABILITIES=all

help: ## Show this list
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-14s %s\n", $$1, $$2}'

up: ## Start the API, the extraction worker and Redis
	docker compose up -d --build --wait

up-fake: ## The same plus the fake drape worker (no GPU needed)
	SIMULATOR=fake docker compose --profile fake up -d --build --wait

up-gpu: ## The same plus the real drape worker (needs an NVIDIA GPU)
	SIMULATOR=warp docker compose --profile gpu up -d --build --wait

down: ## Stop everything and keep the data
	docker compose --profile fake --profile gpu down

logs: ## Follow the logs
	docker compose --profile fake --profile gpu logs -f

images-test:
	docker build -f apps/api/Dockerfile --target test -t $(API_IMAGE) .
	docker build -f apps/worker/Dockerfile --target test -t $(WORKER_IMAGE) .

test: images-test ## Lint and run every test that needs no GPU and no AI key
	docker run --rm $(API_IMAGE)
	docker run --rm $(WORKER_IMAGE)

gpu-smoke: ## Drape one T-shirt on the mean body and report time, failures and scores
	docker build -f apps/worker/Dockerfile --target gpu -t $(GPU_IMAGE) .
	$(RUN) $(GPU) $(GPU_IMAGE) python -m gpu_worker.smoke --out /work/smoke

evaluate: images-test ## Write docs/evaluation.md and its CSV files (GPU rows stay "not run")
	$(RUN) -e LLM_PROVIDER -e LLM_MODEL -e ANTHROPIC_API_KEY $(API_IMAGE) python eval/extraction.py
	$(RUN) $(WORKER_IMAGE) python eval/geometry.py
	$(RUN) $(API_IMAGE) python eval/report.py

evaluate-gpu: evaluate ## The same, then the tight-to-loose sweep on the GPU
	docker build -f apps/worker/Dockerfile --target gpu -t $(GPU_IMAGE) .
	$(RUN) $(GPU) $(GPU_IMAGE) python eval/geometry.py --only-sweep
	$(RUN) $(API_IMAGE) python eval/report.py
