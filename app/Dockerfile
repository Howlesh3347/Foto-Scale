# Harrbor's photos worker: Python, and Google's jpegli for JPG output.
# cjpegli is only published for Intel processors, so it is built here.
FROM ubuntu:24.04 AS jpegli
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git cmake ninja-build clang libpng-dev zlib1g-dev
RUN git clone -q --depth 1 --branch v0.11.1 --recurse-submodules --shallow-submodules https://github.com/libjxl/libjxl /src \
    && CC=clang CXX=clang++ cmake -S /src -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF \
        -DJPEGXL_ENABLE_BENCHMARK=OFF -DJPEGXL_ENABLE_EXAMPLES=OFF -DJPEGXL_ENABLE_MANPAGES=OFF -DJPEGXL_ENABLE_DOXYGEN=OFF \
        -DJPEGXL_ENABLE_JNI=OFF -DJPEGXL_ENABLE_OPENEXR=OFF -DJPEGXL_ENABLE_SJPEG=OFF -DJPEGXL_ENABLE_PLUGINS=OFF -DJPEGXL_ENABLE_VIEWERS=OFF \
    && ninja -C /build cjpegli && strip -o /cjpegli /build/tools/cjpegli

FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PHOTOS_WORKER_DATA=/data PHOTOS_WORKER_PORT=8765 HOME=/data
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pip libpng16-16t64 curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=jpegli /cjpegli /usr/local/bin/cjpegli

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --break-system-packages --ignore-installed -r requirements.txt
COPY photos_worker ./photos_worker
COPY extension ./extension
COPY extension-signed ./extension-signed

EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=10s CMD curl -fs http://127.0.0.1:8765/api/health || exit 1
CMD ["python3", "-m", "photos_worker"]
