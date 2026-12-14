# @author ssrjkk | volley
# Multi-stage build for minimal image size
# Stage 1: Builder
FROM ubuntu:24.04 AS builder

ARG DEBIAN_FRONTEND=noninteractive
ENV TZ=Etc/UTC

# Use the same system dependencies as the Ubuntu CI build.
RUN apt-get update && apt-get install -y --no-install-recommends \
    cmake ninja-build g++-13 libboost-system-dev libssl-dev \
    libyaml-cpp-dev nlohmann-json3-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY . .
ARG BUILD_JOBS=2
RUN cmake -B build-release -G Ninja \
    -DCMAKE_CXX_COMPILER=g++-13 \
    -DCMAKE_BUILD_TYPE=Release \
    -DVOLLEY_BUILD_PYTHON=OFF \
    -DVOLLEY_BUILD_TESTS=OFF \
    -DCMAKE_INSTALL_PREFIX=/install \
    && cmake --build build-release --parallel "$BUILD_JOBS" \
    && cmake --install build-release

# Stage 2: Runtime image (minimal)
FROM ubuntu:24.04 AS runtime

ARG DEBIAN_FRONTEND=noninteractive

# Install only runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl libstdc++6 libgcc-s1 libyaml-cpp0.8 \
    libboost-system1.83.0 libssl3t64 \
    && rm -rf /var/lib/apt/lists/*

# Ubuntu 24.04 ships uid 1000. Preserve the uid expected by Helm.
RUN if id ubuntu >/dev/null 2>&1; then \
        usermod -l volley -d /home/volley -m ubuntu && groupmod -n volley ubuntu; \
    else useradd -m -u 1000 volley; fi && \
    mkdir -p /var/log/volley && \
    chown -R volley:volley /var/log/volley

# Copy binaries from builder
COPY --from=builder /install/bin/* /usr/local/bin/

# Copy default configs
COPY scenarios /etc/volley/scenarios

WORKDIR /home/volley

USER volley

# Expose metrics port
EXPOSE 9090

# Health check
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:9090/metrics || exit 1

ENTRYPOINT ["volley"]
CMD ["--help"]

# Labels for metadata
LABEL org.opencontainers.image.title="volley" \
      org.opencontainers.image.description="C++20 Load Testing Platform" \
      org.opencontainers.image.authors="volley contributors" \
      org.opencontainers.image.source="https://github.com/ssrjkk/volley" \
      org.opencontainers.image.licenses="Apache-2.0"
