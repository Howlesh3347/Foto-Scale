# Foto Scale: Python + a real Chromium (Playwright), a virtual screen and noVNC for signing in to Topaz,
# libvips for Magic Kernel Sharp and Google's jpegli for JPG output.
# cjpegli is only published for Intel processors, so it is built here.
FROM ubuntu:24.04 AS jpegli
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git cmake ninja-build clang libpng-dev zlib1g-dev
RUN git clone -q --depth 1 --branch v0.11.1 --recurse-submodules --shallow-submodules https://github.com/libjxl/libjxl /src \
    && CC=clang CXX=clang++ cmake -S /src -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF \
        -DJPEGXL_ENABLE_BENCHMARK=OFF -DJPEGXL_ENABLE_EXAMPLES=OFF -DJPEGXL_ENABLE_MANPAGES=OFF -DJPEGXL_ENABLE_DOXYGEN=OFF \
        -DJPEGXL_ENABLE_JNI=OFF -DJPEGXL_ENABLE_OPENEXR=OFF -DJPEGXL_ENABLE_SJPEG=OFF -DJPEGXL_ENABLE_PLUGINS=OFF -DJPEGXL_ENABLE_VIEWERS=OFF \
    && ninja -C /build cjpegli && strip -o /cjpegli /build/tools/cjpegli

FROM mcr.microsoft.com/playwright/python:v1.63.0-noble

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 FOTOSCALE_DATA=/data FOTOSCALE_PORT=8765 \
    FOTOSCALE_NOVNC=/usr/share/novnc PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc novnc websockify libvips42 libpng16-16t64 fonts-noto-cjk curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=jpegli /cjpegli /usr/local/bin/cjpegli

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
