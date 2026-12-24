"""Code shared by the API (Python 3.12) and the GPU worker (Python 3.9)."""

# Part of the drape cache key. Raise it whenever garments, bodies, simulation settings or
# analysis change, so that old results are not reused.
PIPELINE_VERSION = "2"
