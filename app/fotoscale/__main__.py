"""python -m fotoscale : start the web page and the worker."""

import os
import signal

import uvicorn

from . import VERSION
from .config import Settings
from .db import Jobs
from .pipeline import Pipeline
from .server import create_app
from .topaz import TopazDriver


class Context:
    def __init__(self, data_dir, topaz_factory=None, immich_factory=None):
        os.makedirs(data_dir, exist_ok=True)
        self.data_dir = data_dir
        self.settings = Settings(data_dir)
        self.jobs = Jobs(data_dir)
        self.pipeline = Pipeline(self.jobs, self.settings, data_dir, topaz_factory=topaz_factory,
                                 immich_factory=immich_factory)


def real_topaz(data_dir):
    def make(s):
        d = TopazDriver(data_dir, s["topaz_url"], tuple(s["human_delay"]))
        d.start()
        return d
    return make


def main():
    data = os.environ.get("FOTOSCALE_DATA", "/data")
    port = int(os.environ.get("FOTOSCALE_PORT", "8765"))
    ctx = Context(data, topaz_factory=real_topaz(data))
    ctx.pipeline.start()
    print("Foto Scale %s on port %d" % (VERSION, port), flush=True)
    signal.signal(signal.SIGTERM, lambda *a: (ctx.pipeline.stop(), os._exit(0)))
    uvicorn.run(create_app(ctx), host="0.0.0.0", port=port, log_level="warning")


if __name__ == "__main__":
    main()
