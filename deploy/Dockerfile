# One image for the agents, the control plane and the launcher.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

WORKDIR /src
# The versions the project was built with; pyproject.toml says what is needed.
COPY requirements.txt pyproject.toml README.md LICENSE ./
RUN grep -Ev '^(#|-e|pytest|mlflow|$)' requirements.txt > pinned.txt \
 && pip install --no-cache-dir --disable-pip-version-check -r pinned.txt
COPY src ./src
RUN pip install --no-cache-dir --disable-pip-version-check '.[control]' \
 && rm -rf /src/* \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin monkey \
 && install -d -o 10001 -g 10001 -m 700 /data /data/agents /control \
 && install -d -m 1777 /run/launcher

WORKDIR /
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Search by meaning uses many threads. Without this, each keeps memory of its own, of the 1 GB that an agent has.
ENV MALLOC_ARENA_MAX=2
USER 10001:10001
