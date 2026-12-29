# The image that turns documents into Markdown, for the step "Convert to Markdown". It is large, so only ./monkey up --with-converter
# makes it. It has everything inside, since it runs without a network.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

COPY deploy/converter/requirements.txt deploy/converter/models.py /tmp/
# The usual builds of torch come with 4 GB for graphics cards. These are for the processor alone.
RUN pip install --no-cache-dir --disable-pip-version-check --index-url https://download.pytorch.org/whl/cpu torch==2.16.0 torchvision==0.29.2 \
 && pip install --no-cache-dir --disable-pip-version-check -r /tmp/requirements.txt \
 && python /tmp/models.py /models \
 && rm -r /tmp/requirements.txt /tmp/models.py \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin monkey
COPY src/search_monkey_connectors /app/search_monkey_connectors

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
USER 10001:10001
CMD ["python", "-m", "search_monkey_connectors.convert", "/collect"]
