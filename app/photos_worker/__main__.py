"""python -m photos_worker: takes orders and does the work."""

import os
import signal

import uvicorn

from . import VERSION
from .config import Settings
from .db import Jobs
from .library import Library
from .pipeline import Pipeline
from .server import create_app


class Context:
    def __init__(self, data_dir, library):
        os.makedirs(data_dir, exist_ok=True)
        self.data_dir = data_dir
        self.settings = Settings(data_dir)
        self.jobs = Jobs(data_dir)
        self.pipeline = Pipeline(self.jobs, self.settings, data_dir, library)


def main():
    data = os.environ.get("PHOTOS_WORKER_DATA", "/data")
    port = int(os.environ.get("PHOTOS_WORKER_PORT", "8765"))
    ctx = Context(data, Library(os.environ.get("PHOTOS_WORKER_LIBRARY", "http://harrbor-api:8080"),
                                os.environ.get("PHOTOS_WORKER_TOKEN_FILE", "/link/token")))
    ctx.pipeline.start()
    print("Photos worker %s on port %d" % (VERSION, port), flush=True)
    signal.signal(signal.SIGTERM, lambda *a: (ctx.pipeline.stop(), os._exit(0)))
    uvicorn.run(create_app(ctx), host="0.0.0.0", port=port, log_level="warning")


if __name__ == "__main__":
    main()
