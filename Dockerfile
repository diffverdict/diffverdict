# DiffVerdict: pillar-based PR review gate (with the agenteval package for agent-eval gating).
# Pure Python stdlib, no pip dependencies.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    DIFFVERDICT_HOST=0.0.0.0

WORKDIR /app
COPY diffverdict/ ./diffverdict/
COPY agenteval/ ./agenteval/
COPY examples/agent-eval/ ./examples/agent-eval/
COPY benchmark/ ./benchmark/
COPY tests/ ./tests/
COPY diffverdict.toml ./

# run as an unprivileged user (DiffVerdict would flag its own Dockerfile otherwise)
RUN useradd --uid 10001 --no-create-home diffverdict \
    && mkdir -p /data && chown diffverdict /data \
    && python -m unittest discover -s tests -q
USER diffverdict

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz',timeout=2)"

ENTRYPOINT ["python", "-m", "diffverdict"]
CMD ["serve"]
