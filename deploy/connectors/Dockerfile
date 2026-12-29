# The image of connectors, which collect documents. Agents and the control plane have another, ../Dockerfile.
# The two share no code but src/search_monkey_connectors, which the control plane has as well.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

COPY deploy/connectors/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin monkey
COPY src/search_monkey_connectors /app/search_monkey_connectors

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["python", "-m", "search_monkey_connectors", "/collect"]
