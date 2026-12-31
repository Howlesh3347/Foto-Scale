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

# What can be done with a picture. Photos, the browser extension and the phone's share sheet all use these.
CHOICES = [
    {"id": "save", "title": "Save", "about": "As it is"},
    {"id": "upscale", "title": "Upscale", "about": "Keeps the full-size file", "to": "Automation"},
    {"id": "upscale_reduce", "title": "Upscale and reduce size", "about": "Same look, much smaller file", "to": "Automation"},
    {"id": "reduce", "title": "Reduce size", "about": "No upscaling, only a smaller file", "to": "Automation"},
]
SHARE = ["save", "upscale", "upscale_reduce"]
MODES = [c["id"] for c in CHOICES]
OLD_MODES = {"send": "save", "process": "upscale_reduce"}      # extensions from before 0.4.0

DEFAULTS = {
    "capture_token": "",                    # filled in on first start
    "upscale_model": "Wonder 4",
    "upscale_factor": 6,                    # at most; less where max_megapixels asks for it
    "max_megapixels": 100,
    "output_format": "webp",
    "webp_quality": 90,
    "jpegli_distance": 1.2,
    "stack_original": True,
    # Harrbor's share sheet on the phone
    "share_ask": False,                     # show the choices each time instead of sending at once
    "share_mode": "save",
    "share_album": "last",                  # an album's id, "" for none, "last" for the one used last on that phone
    "paused": False,
    "per_page": 50,                         # pictures on one page of the queue
    "remind_hours": 3,                      # the phone reminds of what is left after this long without progress; 0: never
}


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
        if k == "output_format":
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
        elif k in ("stack_original", "paused", "share_ask"):
            v = bool(v)
        elif k == "share_mode":
            if v not in SHARE:
                raise SettingsError("unknown choice for sharing")
        elif k == "share_album":
            v = str(v or "").strip()[:64]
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
            self.values["capture_token"] = "hp_" + secrets.token_hex(24)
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

    def public(self):
        """Without the token."""
        return {k: v for k, v in self.get().items() if k != "capture_token"}
