# Preparation network only. Keep the PG major, extension and data owner fixed.
FROM pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30
RUN test "$(id -u postgres)" = 999 && test "$(id -g postgres)" = 999 \
 && apt-get -o APT::Update::Error-Mode=any update \
 && apt-get install -y --only-upgrade --no-install-recommends libc6 libc-bin libc-l10n locales passwd login.defs libzstd1 zstd \
 && rm -rf /var/lib/apt/lists/* && rm /usr/local/bin/gosu
USER 999:999
RUN postgres --version | grep ' 16\.' && test -r "$(pg_config --sharedir)/extension/vector.control"
