FROM haproxy:3.2-alpine@sha256:8599e41b8a250dbec0e12c70f3a824cd3e447354aacc0083c27cfbec8cd0bcf5
USER root
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client
USER haproxy
