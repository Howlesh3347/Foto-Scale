"""Settings, kept in <data>/settings.json. Every value has a default; unknown keys are dropped."""

import copy
import json
import os
import secrets
import threading

OUTPUT_FORMATS = ["webp", "match"]          # match: JPG originals become jpegli JPG, the rest WebP
MODELS = ["Wonder 4", "Wonder 3.5", "Wonder 3"]
FACTORS = [2, 4, 6]
LONGEST_SIDE = 32000                        # Gigapixel's own limit for a finished picture

# What can be done with a picture. The page, the browser extension, Harrbor's share sheet and Immich all use these.
CHOICES = [
    {"id": "save", "title": "Save", "about": "As it is"},
    {"id": "upscale", "title": "Upscale", "about": "Keeps the full-size file", "to": "Foto Scale"},
    {"id": "upscale_reduce", "title": "Upscale and reduce size", "about": "Same look, much smaller file", "to": "Foto Scale"},
    {"id": "reduce", "title": "Reduce size", "about": "No upscaling, only a smaller file", "to": "Foto Scale"},
]
SHARE = ["save", "upscale", "upscale_reduce"]
MODES = [c["id"] for c in CHOICES]
OLD_MODES = {"send": "save", "process": "upscale_reduce"}      # extensions from before 0.4.0

DEFAULTS = {
    # 0.3.0: Immich as Harrbor's server runs it; reached inside the server, so Immich can stay behind the sign-in
    "immich_url": os.environ.get("FOTOSCALE_IMMICH_URL") or "http://immich_migrated-immich-1:2283",
    "immich_key": "",
    "capture_token": "",                    # filled in on first start
    "upscale_model": "Wonder 4",
    "upscale_factor": 6,
    "upscale_cloud": True,                  # Topaz's computers instead of your own graphics card
    "output_format": "webp",
    "webp_quality": 90,
    "jpegli_distance": 1.2,
    "tag_root": "Foto Scale",
    "from_immich": True,                    # tags in Immich start work (see orders in pipeline.py)
    "stack_original": True,
    "paused": False,
}

TAGS = {"waiting": "Waiting", "finished": "Finished", "failed": "Failed"}
OLD_TAGS = ["Downloaded", "Downscaled", "Upscaled"]            # from before 0.4.0; nothing uses them
# Giving a picture one of these tags in Immich, on the web or in the phone app, starts the work.
ORDERS = {"Upscale": "upscale", "Upscale and reduce size": "upscale_reduce", "Reduce size": "reduce"}


class SettingsError(ValueError):
    pass


def _num(v, lo, hi, name, cast=float):
    try:
        v = cast(v)
    except (TypeError, ValueError):
        raise SettingsError("%s must be a number" % name)
    if not lo <= v <= hi:
        raise SettingsError("%s must be between %s and %s" % (name, lo, hi))
    return v


def validate(new, current):
    """The settings after applying `new` (a partial dict) to `current`. Raises SettingsError."""
    s = copy.deepcopy(current)
    for k, v in (new or {}).items():
        if k not in DEFAULTS or k == "capture_token":
            continue
        if k == "immich_url":
            v = str(v).strip()
            if not v.startswith(("http://", "https://")):
                raise SettingsError("%s must start with http:// or https://" % k)
            v = v.rstrip("/")
        elif k == "immich_key":
            v = str(v).strip()
            if v.startswith("•"):            # the masked value came back unchanged
                continue
        elif k == "output_format":
            if v not in OUTPUT_FORMATS:
                raise SettingsError("unknown output format")
        elif k == "upscale_model":
            if v not in MODELS:
                raise SettingsError("unknown model")
        elif k == "upscale_factor":
            v = _num(v, 2, 6, "Scale", int)
            if v not in FACTORS:
                raise SettingsError("Scale must be 2, 4 or 6")
        elif k == "webp_quality":
            v = _num(v, 50, 100, "WebP quality", int)
        elif k == "jpegli_distance":
            v = _num(v, 0.5, 3.0, "jpegli strength")
        elif k in ("stack_original", "paused", "upscale_cloud", "from_immich"):
            v = bool(v)
        elif k == "tag_root":
            v = str(v).strip()
            if not v:
                raise SettingsError("%s can't be empty" % k)
        s[k] = v
    return s


class Settings:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "settings.json")
        self.lock = threading.Lock()
        self.values = copy.deepcopy(DEFAULTS)
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
            self.values.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass
        if not self.values["capture_token"]:
            self.values["capture_token"] = "fs_" + secrets.token_hex(24)
            self._save()

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.values, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def get(self, key=None):
        with self.lock:
            return copy.deepcopy(self.values if key is None else self.values[key])

    def update(self, new):
        with self.lock:
            self.values = validate(new, self.values)
            self._save()
            return copy.deepcopy(self.values)

    def new_token(self):
        with self.lock:
            self.values["capture_token"] = "fs_" + secrets.token_hex(24)
            self._save()
            return self.values["capture_token"]

    def public(self):
        """For the page: the Immich key is masked."""
        v = self.get()
        k = v.get("immich_key") or ""
        v["immich_key"] = ("•" * 8 + k[-4:]) if k else ""
        return v
