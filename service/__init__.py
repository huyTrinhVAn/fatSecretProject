"""HTTP service around the guarded agent (FastAPI; AWS Lambda via Mangum).

Kept outside `nutriguard/` on purpose: the CI gate hashes `nutriguard/` to know whether
eval results are fresh, and serving code doesn't change agent behaviour.
"""
