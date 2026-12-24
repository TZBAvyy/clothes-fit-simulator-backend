# Build from the repository root: docker build -f apps/worker/Dockerfile --target gpu .
#
#   fake  small image with only the fake simulator
#   cad   adds GarmentCode: patterns and mannequins, but no simulation
#   test  cad plus pytest
#   gpu   adds the Warp fork, compiled for CUDA. Non-commercial use only; see /licenses.

FROM python:3.9-slim-bookworm AS fake
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore
RUN useradd --uid 10001 --create-home app && mkdir -p /storage /home/app/.cache \
    && chown -R app /storage /home/app/.cache
COPY packages/fitcore /src/fitcore
COPY apps/worker /src/worker
RUN pip install "/src/fitcore[s3]" /src/worker
WORKDIR /tmp
# The container's /tmp belongs to this worker alone, so files of a killed job can go.
ENV SIMULATOR=fake CLEAN_TEMP_ON_START=1
USER app
CMD ["python", "-m", "gpu_worker.main"]

FROM python:3.9-slim-bookworm AS garmentcode
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates
ARG GARMENTCODE_COMMIT=3b3c23cff7fb541238da3bfa3dbe8263ab8a97eb
RUN git init -q /opt/GarmentCode && cd /opt/GarmentCode \
    && git remote add origin https://github.com/maria-korosteleva/GarmentCode \
    && git fetch -q --depth 1 origin "$GARMENTCODE_COMMIT" && git checkout -q FETCH_HEAD && rm -rf .git

FROM fake AS cad
USER root
# EGL draws the simulator's images without a screen. Cairo is needed by pygarment.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libegl1 libegl-mesa0 libgles2 libgl1 libgomp1 libcairo2 libglib2.0-0 procps \
    && rm -rf /var/lib/apt/lists/*
RUN pip install "/src/worker[drape]"
COPY --from=garmentcode /opt/GarmentCode /opt/GarmentCode
RUN mkdir /licenses && cp /opt/GarmentCode/LICENSE* /licenses/GarmentCode-LICENSE
ENV PYTHONPATH=/opt/GarmentCode GARMENTCODE_DIR=/opt/GarmentCode PYOPENGL_PLATFORM=egl
RUN python -c "import pygarment.meshgen.boxmeshgen"
USER app

FROM cad AS test
USER root
RUN pip install pytest "moto[s3]"
WORKDIR /repo
COPY . /repo
ENV PYTHONPATH=/repo/packages/fitcore:/repo/apps/worker:/opt/GarmentCode
CMD ["pytest", "-q", "-p", "no:cacheprovider", "packages/fitcore", "apps/worker"]

FROM nvidia/cuda:11.8.0-devel-ubuntu22.04 AS warp
# The CUDA package source is not needed: the toolkit is already in this image.
RUN rm -f /etc/apt/sources.list.d/*cuda* && apt-get update && apt-get install -y --no-install-recommends git git-lfs ca-certificates python3 python3-numpy
ARG WARP_COMMIT=63baf6855efdd89b2834b74640f84b3bb0d86b50
# Git LFS holds only example scenes here, which are not needed.
ENV GIT_LFS_SKIP_SMUDGE=1
RUN git init -q /opt/warp && cd /opt/warp \
    && git remote add origin https://github.com/maria-korosteleva/NvidiaWarp-GarmentCode \
    && git fetch -q --depth 1 origin "$WARP_COMMIT" && git checkout -q FETCH_HEAD
WORKDIR /opt/warp
# --no_standalone leaves out Warp's compiler for CPU kernels, which would need a separate LLVM download.
RUN python3 build_lib.py --cuda_path=/usr/local/cuda --no_standalone && test -f warp/bin/warp.so \
    && rm -rf .git exts docs examples

FROM cad AS gpu
USER root
COPY --from=warp /opt/warp /opt/warp
RUN cp /opt/warp/LICENSE.md /licenses/Warp-GarmentCode-LICENSE.md && cp -r /opt/warp/licenses /licenses/warp \
    && pip install --no-build-isolation -e /opt/warp
RUN python -c "import warp"
ENV SIMULATOR=warp
USER app
