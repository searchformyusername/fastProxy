FROM python:3.14-alpine AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY fastProxy/ fastProxy/

FROM base AS test
COPY pyproject.toml README.md PYPI.md LICENSE cli.py ./
RUN python -m pip install --no-cache-dir ".[dev]"
COPY tests/ tests/
CMD ["python", "-m", "pytest", "-q", "--cov=fastProxy", "--cov-report=term-missing"]

FROM base AS runtime
ENV PYTHONPATH=/app
# Cache only modules loaded by the CLI and public APIs. Runtime stays read-only.
RUN PYTHONDONTWRITEBYTECODE= python -P -c 'from fastProxy import cli, fetch_proxies, select_gateway, ProxySourceManager; cli.main(["--help"])' > /dev/null
RUN mkdir /work && chown 65532:65532 /work
WORKDIR /work
USER 65532:65532
ENTRYPOINT ["python", "-P", "-m", "fastProxy"]
