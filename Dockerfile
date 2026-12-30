# Build the frontend and stage its verified matching editor before docker build.
FROM node:22-bookworm-slim AS node
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 GALPI_HOME=/data/galpi
WORKDIR /app
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends poppler-utils python3-gi gir1.2-rsvg-2.0 util-linux libstdc++6 chromium chromium-sandbox fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
# Only the executable is needed for weekly HWPX assembly.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY requirements.lock requirements-link.txt /tmp/
RUN grep -Ev '^(pytest|iniconfig|pluggy|Pygments)==' /tmp/requirements.lock >/tmp/runtime.txt \
 && pip install --no-cache-dir --only-binary=:all: pip==26.3 \
 && pip install --no-cache-dir --only-binary=:all: -r /tmp/runtime.txt -r /tmp/requirements-link.txt \
 && pip check && python -m pip uninstall -y pip && node --version \
 && mkdir /data && chown 10001:10001 /data
ARG ONEDIT_VERSION=2.1.0
COPY galpi/ galpi/
COPY docs/examples/ docs/examples/
COPY dist/ dist/
COPY .onedit/releases/${ONEDIT_VERSION}/ .onedit/releases/${ONEDIT_VERSION}/
RUN ln -s "releases/$ONEDIT_VERSION" .onedit/current \
 && cmp dist/onedit.json .onedit/current/release.json \
 && chmod -R a+rX /app
USER 10001:10001
RUN python -c "import galpi.standalone, galpi.website; from galpi.plugin_examples import example; example('html'); example('zip')"
EXPOSE 8000
CMD ["python","-m","uvicorn","galpi.standalone:create_site","--factory","--host","0.0.0.0","--port","8000","--timeout-graceful-shutdown","30","--no-access-log"]
