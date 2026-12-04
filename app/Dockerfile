# Foto Scale: Python + a real Chromium (Playwright), a virtual screen and noVNC for signing in to Topaz,
# libvips for Magic Kernel Sharp and Google's jpegli for JPG output.
FROM mcr.microsoft.com/playwright/python:v1.63.0-noble

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 FOTOSCALE_DATA=/data FOTOSCALE_PORT=8765 \
    FOTOSCALE_NOVNC=/usr/share/novnc PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc novnc websockify libvips42 fonts-noto-cjk curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ARG JXL=0.11.1
RUN curl -fsSL "https://github.com/libjxl/libjxl/releases/download/v${JXL}/jxl-linux-x86_64-static-v${JXL}.tar.gz" \
        | tar -xz -C /tmp && install -m 755 "$(find /tmp -name cjpegli -type f | head -1)" /usr/local/bin/cjpegli \
    && rm -rf /tmp/* && cjpegli --version >/dev/null 2>&1 || true

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --break-system-packages --ignore-installed -r requirements.txt
COPY fotoscale ./fotoscale
COPY extension ./extension
COPY extension-signed ./extension-signed
COPY entrypoint.sh /entrypoint.sh

EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=10s CMD curl -fs http://127.0.0.1:8765/api/health || exit 1
ENTRYPOINT ["/entrypoint.sh"]
