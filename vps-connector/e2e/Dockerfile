FROM ubuntu:24.04
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates cron python3-venv \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/fake \
    && /opt/fake/bin/pip install --no-cache-dir 'fastapi>=0.115,<1' 'uvicorn>=0.34,<1'
ENV PATH="/opt/fake/bin:/opt/harness:${PATH}" \
    PYTHONPATH="/fake/src" \
    HOME="/home/demarly" \
    HERMES_HOME="/home/demarly/.hermes"
COPY hermes /opt/harness/hermes
COPY fixture.py /opt/harness/fixture.py
RUN chmod 755 /opt/harness/hermes && useradd --create-home demarly
USER demarly
CMD ["sleep", "infinity"]
