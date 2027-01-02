# The image of connectors, which collect documents. Agents and the control plane have another, ../Dockerfile.
# The two share no code but src/search_monkey_connectors, which the control plane has as well.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

COPY deploy/connectors/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin monkey
COPY src/search_monkey_connectors /app/search_monkey_connectors

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["python", "-m", "search_monkey_connectors", "/collect"]
