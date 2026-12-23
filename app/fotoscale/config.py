"""Settings, kept in <data>/settings.json. Every value has a default; unknown keys are dropped."""

import copy
import json
import os
import secrets
import threading

DOWNSCALERS = ["lanczos3", "catmull-rom", "magic-kernel-sharp", "area"]
OUTPUT_FORMATS = ["webp", "match"]          # match: JPG originals become jpegli JPG, the rest WebP

DEFAULTS = {
    # 0.3.0: Immich as Harrbor's server runs it; reached inside the server, so Immich can stay behind the sign-in
    "immich_url": os.environ.get("FOTOSCALE_IMMICH_URL") or "http://immich_migrated-immich-1:2283",
    "immich_key": "",
    "capture_token": "",                    # filled in on first start
    "topaz_url": "https://app.topazlabs.com/",
    "topaz_family": "Wonder",
    "topaz_model": "Wonder 4",
    "topaz_models": {                       # refreshed from the Topaz page; these are the known ones
        "Wonder": ["Wonder 4", "Wonder 3.5", "Wonder 3"],
        "Bloom 2": ["Bloom 2"],
    },
    "max_in_flight": 2,                     # Topaz runs started but not yet downloaded
    "downscaler": "lanczos3",
    "min_mp": 30.0,
    "target_mp": 31.0,
    "max_mp": 32.0,
    "output_format": "webp",
    "webp_quality": 90,
    "jpegli_distance": 1.2,
    "tag_root": "Foto Scale",
    "stack_original": True,
    "human_delay": [0.6, 2.2],              # seconds between steps in the Topaz page, like a person
    "paused": False,
}

TAGS = {"downloaded": "Downloaded", "downscaled": "Downscaled", "upscaled": "Upscaled",
        "finished": "Finished", "failed": "Failed"}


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
        if k in ("immich_url", "topaz_url"):
            v = str(v).strip()
            if not v.startswith(("http://", "https://")):
                raise SettingsError("%s must start with http:// or https://" % k)
            v = v.rstrip("/") + ("/" if k == "topaz_url" else "")
        elif k == "immich_key":
            v = str(v).strip()
            if v.startswith("•"):            # the masked value came back unchanged
                continue
        elif k == "downscaler":
            if v not in DOWNSCALERS:
                raise SettingsError("unknown downscaler")
        elif k == "output_format":
            if v not in OUTPUT_FORMATS:
                raise SettingsError("unknown output format")
        elif k == "max_in_flight":
            v = _num(v, 1, 4, "Pictures in Topaz at once", int)
        elif k == "webp_quality":
            v = _num(v, 50, 100, "WebP quality", int)
        elif k == "jpegli_distance":
            v = _num(v, 0.5, 3.0, "jpegli strength")
        elif k in ("min_mp", "target_mp", "max_mp"):
            v = _num(v, 4, 64, k)
        elif k in ("stack_original", "paused"):
            v = bool(v)
        elif k == "human_delay":
            if not (isinstance(v, (list, tuple)) and len(v) == 2):
                raise SettingsError("human_delay must be [min, max]")
            v = [_num(v[0], 0.1, 10, "delay"), _num(v[1], 0.1, 20, "delay")]
            if v[0] > v[1]:
                raise SettingsError("delay min is above max")
        elif k == "topaz_models":
            if not isinstance(v, dict) or not all(isinstance(x, list) for x in v.values()):
                raise SettingsError("topaz_models must map families to lists")
        elif k in ("topaz_family", "topaz_model", "tag_root"):
            v = str(v).strip()
            if not v:
                raise SettingsError("%s can't be empty" % k)
        s[k] = v
    if not s["min_mp"] <= s["target_mp"] <= s["max_mp"]:
        raise SettingsError("target size must sit between the lowest and highest size")
    tidy_models(s)
    return s


def tidy_models(s):
    """0.2.3: keep the model list and the chosen model sensible.
    - A family listed with only its own name where the known list has real versions ("Wonder": ["Wonder"], saved by
      0.2.1's misread of the real page) gets the known versions back.
    - The chosen family and version must be on the list: else the family's first version (Wonder 4 for Wonder)."""
    models = {k: [str(x) for x in v if str(x).strip()] for k, v in (s.get("topaz_models") or {}).items() if isinstance(v, list)}
    for fam, known in DEFAULTS["topaz_models"].items():
        if fam not in models or not models[fam] or (models[fam] == [fam] and known != [fam]):
            models[fam] = list(known)
    s["topaz_models"] = models
    if s.get("topaz_family") not in models:
        s["topaz_family"] = DEFAULTS["topaz_family"]
    if s.get("topaz_model") not in models[s["topaz_family"]]:
        s["topaz_model"] = models[s["topaz_family"]][0]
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
        before = json.dumps([self.values.get("topaz_models"), self.values.get("topaz_family"), self.values.get("topaz_model")])
        tidy_models(self.values)
        if os.path.exists(self.path) and before != json.dumps([self.values["topaz_models"], self.values["topaz_family"],
                                                              self.values["topaz_model"]]):
            self._save()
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
