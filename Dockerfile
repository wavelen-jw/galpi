# Build the frontend and stage its verified matching editor before docker build.
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS node
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 GALPI_HOME=/data/galpi
WORKDIR /app
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends poppler-utils python3-gi gir1.2-rsvg-2.0 util-linux libstdc++6 chromium chromium-sandbox fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
# Only the executable is needed for weekly HWPX assembly.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY ci/wheels/bootstrap.txt ci/wheels/runtime.txt /tmp/
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/bootstrap.txt \
 && pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/runtime.txt \
 && pip check && python -m pip uninstall -y pip && node --version \
 && mkdir /data && chown 10001:10001 /data
# The browser sandbox needs its helper. Web workers never manage mounts or accounts.
RUN --network=none chmod ug-s /usr/bin/chage /usr/bin/expiry /usr/sbin/unix_chkpwd \
    /usr/lib/dbus-1.0/dbus-daemon-launch-helper /usr/bin/chfn /usr/bin/chsh \
    /usr/bin/gpasswd /usr/bin/mount /usr/bin/newgrp /usr/bin/passwd /usr/bin/su /usr/bin/umount
ARG ONEDIT_VERSION=2.2.27
LABEL io.galpi.onedit.version=$ONEDIT_VERSION
COPY galpi/ galpi/
COPY docs/examples/ docs/examples/
COPY dist/ dist/
COPY .onedit/releases/${ONEDIT_VERSION}/ .onedit/releases/${ONEDIT_VERSION}/
RUN ln -s "releases/$ONEDIT_VERSION" .onedit/current \
 && cmp dist/onedit.json .onedit/current/release.json \
 && chmod -R a+rX /app
COPY --chmod=0444 LICENSE.md /app/LICENSE.md
COPY scripts/image_guard.py /tmp/image_guard.py
RUN --network=none python -I /tmp/image_guard.py && rm /tmp/image_guard.py
USER 10001:10001
RUN --network=none python -I -S -c "import runpy; runpy.run_path('galpi/backend/pdf_guard.py')['restrict_network']()"
RUN --network=none python -c "import galpi.standalone, galpi.website; from galpi.plugin_examples import example; example('html'); example('zip')"
EXPOSE 8000
# Readiness is independent of the elected scheduler. Never restart a healthy standby.
HEALTHCHECK --start-period=60s --interval=10s --timeout=5s --retries=3 \
  CMD ["python","-ISc","from http.client import HTTPConnection; c=HTTPConnection('127.0.0.1',8000,timeout=3); c.request('HEAD','/health/ready'); raise SystemExit(int(c.getresponse().status != 200))"]
CMD ["python","-m","uvicorn","galpi.standalone:create_site","--factory","--host","0.0.0.0","--port","8000","--timeout-graceful-shutdown","30","--no-access-log"]
