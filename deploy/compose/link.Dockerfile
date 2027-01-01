ARG BASE=galpi:local
FROM ${BASE}
ARG ONEDIT_VERSION
ARG LINK_PIN
ARG SDK_PIN
LABEL io.galpi.link.version="${ONEDIT_VERSION}" io.galpi.link.sha256="${LINK_PIN}"
USER root
RUN test "$(cat /app/dist/onedit-live.sha256)" = "$SDK_PIN" \
 && test "$(node -p 'require("/app/dist/onedit.json").version')" = "$ONEDIT_VERSION" \
 && install -d -o 10001 -g 10001 -m 0700 /bridge /data
COPY --chown=10001:10001 workspace/ /opt/galpi-link/
COPY --chmod=0444 serve.mjs /opt/galpi-link/serve.mjs
WORKDIR /opt/galpi-link
USER 10001:10001
HEALTHCHECK --start-period=40s --interval=10s --timeout=5s --retries=3 \
  CMD ["node","serve.mjs","--probe"]
# Workspace ports only fence writers in one network namespace. Lock the
# persistent directory as well, including when a second project is started.
CMD ["flock","--nonblock","--no-fork","/data","node","serve.mjs"]
