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
    "upscale_factor": 6,                    # at most; less where max_megapixels asks for it
    "max_megapixels": 100,
    "output_format": "webp",
    "webp_quality": 90,
    "jpegli_distance": 1.2,
    "tag_root": "Foto Scale",
    "from_immich": True,                    # tags in Immich start work (see orders in pipeline.py)
    "stack_original": True,
    "auto_tags": True,                      # every album has its tag (AUTO_MODE), kept in step with the albums
    "leave_album": True,                    # with an album tag: out of the album Foto Scale once saved it into
    # Harrbor's share sheet on the phone
    "share_ask": False,                     # show the choices each time instead of sending at once
    "share_mode": "save",
    "share_album": "last",                  # an album's id, "" for none, "last" for the one used last on that phone
    "paused": False,
    "per_page": 50,                         # pictures on one page of the queue
    "remind_hours": 3,                      # the phone reminds of what is left after this long without progress; 0: never
}

TAGS = {"waiting": "Waiting", "finished": "Finished", "failed": "Failed"}
OLD_TAGS = ["Downloaded", "Downscaled", "Upscaled"]            # from before 0.4.0; nothing uses them
# Giving a picture one of these tags in Immich, on the web or in the phone app, starts the work.
# A tag below one of them, named after an album, also puts the result there: "Foto Scale/Upscale/Wallpapers".
ORDERS = {"Upscale": "upscale", "Upscale and reduce size": "upscale_reduce", "Reduce size": "reduce"}
AUTO_MODE = "upscale_reduce"
# The original goes to Immich's trash once there is a finished picture.
DROP = "Delete original"


def album_label(name):
    """An album's name as a tag. "/" would start another level there."""
    return str(name).replace("/", "-").strip()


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
        elif k == "max_megapixels":
            v = _num(v, 10, 500, "Largest result", int)
        elif k == "per_page":
            v = _num(v, 5, 200, "Pictures per page", int)
        elif k == "remind_hours":
            v = _num(v, 0, 72, "Reminder", int)
        elif k == "webp_quality":
            v = _num(v, 50, 100, "WebP quality", int)
        elif k == "jpegli_distance":
            v = _num(v, 0.5, 3.0, "jpegli strength")
        elif k in ("stack_original", "paused", "from_immich", "leave_album", "share_ask", "auto_tags"):
            v = bool(v)
        elif k == "share_mode":
            if v not in SHARE:
                raise SettingsError("unknown choice for sharing")
        elif k == "share_album":
            v = str(v or "").strip()[:64]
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
