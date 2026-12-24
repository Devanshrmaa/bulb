"""Load bulbs and settings.

Bulbs come from ``config.json`` (written by you, see config.example.json) or,
if that lists none, straight from the ``devices.json`` that
``python -m tinytuya wizard`` creates. Panel settings are saved to
``settings.json`` so they survive restarts. All three files are gitignored.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields

from .bulbs import METHODS, TRANSITIONS, BulbConfig
from .color import AREAS, STYLES, ColorSettings

log = logging.getLogger("screen_sync.config")

# Tuya product categories that are lights.
LIGHT_CATEGORIES = {"dj", "dd", "dc", "fwd", "xdd", "fsd", "gyd", "tyndj"}


@dataclass
class SyncSettings(ColorSettings):
    smoothness: float = 0.55         # 0 = instant, 1 = very slow glide
    capture_fps: float = 20.0        # screen reads per second
    max_updates_per_second: float = 12.0  # colours per bulb per second; a slow bulb gets fewer by itself
    transition: str = "fade"         # music mode: "fade" glides on the bulb, "jump" snaps
    monitor: int = 1                 # 1 = primary screen, 2 = second screen, 0 = all screens

    def update(self, values: dict) -> list[str]:
        """Apply a dict of changes with validation. Returns the keys changed."""
        changed = []
        for f in fields(self):
            if f.name not in values:
                continue
            raw = values[f.name]
            current = getattr(self, f.name)
            if isinstance(current, bool):
                value = bool(raw)
            elif isinstance(current, int):
                value = int(raw)
            elif isinstance(current, float):
                value = float(raw)
            else:
                value = str(raw)
            value = _validate(f.name, value)
            if value != current:
                setattr(self, f.name, value)
                changed.append(f.name)
        return changed


_RANGES = {
    "saturation_boost": (0.5, 2.5),
    "max_brightness": (0.02, 1.0),
    "min_brightness": (0.01, 1.0),
    "follow_brightness": (0.0, 1.0),
    "black_level": (0.0, 0.4),
    "smoothness": (0.0, 1.0),
    "capture_fps": (2.0, 60.0),
    "max_updates_per_second": (1.0, 20.0),
    "monitor": (0, 16),
}
_CHOICES = {"style": STYLES, "area": AREAS, "transition": TRANSITIONS}


def _validate(name: str, value):
    if name in _RANGES:
        lo, hi = _RANGES[name]
        return type(value)(min(hi, max(lo, value)))
    if name in _CHOICES and value not in _CHOICES[name]:
        raise ValueError(f"{name} must be one of {', '.join(_CHOICES[name])}")
    return value


def load_settings(path: str) -> SyncSettings:
    s = SyncSettings()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                s.update(json.load(fh))
        except (OSError, ValueError) as exc:
            log.warning("ignoring %s: %s", path, exc)
    return s


def save_settings(path: str, s: SyncSettings, per_bulb: dict | None = None) -> None:
    data = asdict(s)
    if per_bulb:
        data["bulbs"] = per_bulb  # panel choices per bulb id: area, method
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def _bulb_from_dict(d: dict) -> BulbConfig | None:
    dev_id = str(d.get("id") or d.get("dev_id") or "").strip()
    key = str(d.get("key") or d.get("local_key") or "").strip()
    if not dev_id or not key:
        return None
    version = d.get("version")
    try:
        version = float(version) if version not in (None, "") else None
    except (TypeError, ValueError):
        version = None
    method = str(d.get("method", "auto"))
    area = d.get("area") or None
    if area is not None and area not in AREAS:
        log.warning("bulb %s: unknown area %r, using the global area", dev_id, area)
        area = None
    return BulbConfig(
        id=dev_id,
        key=key,
        name=str(d.get("name") or ""),
        ip=str(d.get("ip") or d.get("address") or "Auto"),
        version=version,
        area=area,
        method=method if method in METHODS else "auto",
        bulb_type=d.get("bulb_type") or None,
        port=int(d.get("port") or 6668),
        enabled=bool(d.get("enabled", True)),
    )


def load_bulbs(config_path: str, devices_path: str) -> tuple[list[BulbConfig], str]:
    """Return (bulbs, where they came from)."""
    if os.path.exists(config_path):
        with open(config_path, encoding="utf-8") as fh:
            data = json.load(fh)
        bulbs = [b for b in (_bulb_from_dict(d) for d in data.get("bulbs", [])) if b]
        bulbs = [b for b in bulbs if b.enabled]
        if bulbs:
            return bulbs, config_path

    if os.path.exists(devices_path):
        with open(devices_path, encoding="utf-8") as fh:
            devices = json.load(fh)
        if isinstance(devices, list):
            has_categories = any(d.get("category") for d in devices)
            picked = [
                d for d in devices
                if not has_categories or d.get("category") in LIGHT_CATEGORIES
            ]
            bulbs = [b for b in (_bulb_from_dict(d) for d in picked) if b]
            if bulbs:
                return bulbs, devices_path

    return [], ""
