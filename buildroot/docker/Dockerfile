FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG NODE_MAJOR=22
ARG BUILDER_UID=1000
ARG BUILDER_GID=1000

# Install Buildroot host prerequisites + Node.js runtime tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    bc \
    binutils \
    bison \
    build-essential \
    bzip2 \
    ca-certificates \
    cpio \
    curl \
    file \
    findutils \
    flex \
    gawk \
    git \
    gnupg \
    gzip \
    libncurses-dev \
    libssl-dev \
    locales \
    make \
    openssl \
    patch \
    perl \
    python3 \
    python3-pip \
    rsync \
    sed \
    tar \
    unzip \
    wget \
    xz-utils \
    zstd \
    && rm -rf /var/lib/apt/lists/* \
    && locale-gen en_US.UTF-8

# Install Node.js 22 LTS for automated React Web UI frontend builds
RUN curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Ensure a non-root builder user exists (Buildroot refuses/warns when run as root)
RUN set -eux; \
    if ! getent group "${BUILDER_GID}" >/dev/null; then \
        groupadd -g "${BUILDER_GID}" builder; \
    fi; \
    existing_user="$(getent passwd "${BUILDER_UID}" | cut -d: -f1 || true)"; \
    if [ -n "${existing_user}" ] && [ "${existing_user}" != "builder" ]; then \
        usermod -l builder -d /home/builder -m "${existing_user}"; \
        groupmod -n builder "$(id -gn builder)" 2>/dev/null || true; \
    elif [ -z "${existing_user}" ]; then \
        useradd -m -u "${BUILDER_UID}" -g "${BUILDER_GID}" -s /bin/bash builder; \
    fi; \
    mkdir -p /br/src /br/dl /br/out /br/ui-build /workspace; \
    chown -R "${BUILDER_UID}:${BUILDER_GID}" /br /home/builder

ENV LANG=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8 \
    HOME=/home/builder \
    RPI_BR_IN_DOCKER=1

USER builder
WORKDIR /workspace
