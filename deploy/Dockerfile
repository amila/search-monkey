# One image for the agents, the control plane and the launcher.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

WORKDIR /src
# The versions the project was built with; pyproject.toml says what is needed.
COPY requirements.txt pyproject.toml README.md LICENSE ./
RUN grep -Ev '^(#|-e|pytest|paramiko|mlflow|$)' requirements.txt > pinned.txt \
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
