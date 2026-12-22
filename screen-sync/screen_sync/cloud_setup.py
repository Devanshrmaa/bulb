"""Fetch bulb IDs and local keys from Tuya's cloud, from inside the app.

This does the same job as ``python -m tinytuya wizard`` without a terminal:
you paste the Access ID / Access Secret of your (free) Tuya IoT cloud project
and it saves ``devices.json``. The secret is used once and never stored.
"""

from __future__ import annotations

import json
import logging
import os

try:
    import tinytuya
except ImportError:  # pragma: no cover
    tinytuya = None

from .config import LIGHT_CATEGORIES

log = logging.getLogger("screen_sync.setup")

REGIONS = {
    "in": "India",
    "sg": "Singapore",
    "eu": "Central Europe",
    "eu-w": "Western Europe",
    "us": "Western America",
    "us-e": "Eastern America",
    "cn": "China",
}


class SetupError(RuntimeError):
    pass


def _cloud_error(res) -> str:
    if isinstance(res, dict):
        payload = res.get("Payload")
        text = str(payload or res.get("Error") or res)
    else:
        text = str(res)
    text = text.replace("Cloud _gettoken() failed: ", "Tuya cloud said ").strip()
    low = text.lower()
    if "sign invalid" in low or "clientid" in low or "1004" in low:
        return text + ": check the Access ID and Access Secret"
    if "permission" in low or "1106" in low or "no permission" in low:
        return (text + ": link your Smart Life account to the cloud project (Devices > Link App Account), "
                "pick the right data center, and check the project's IoT Core service is active")
    if "token" in low:
        return text + ": check the Access ID, Access Secret and data center"
    return text


def fetch_devices(region: str, api_key: str, api_secret: str, device_id: str = "", cloud_factory=None) -> list[dict]:
    """Return the account's devices (each has id, name, key, category, ...)."""
    if region not in REGIONS:
        raise SetupError("Pick your data center")
    api_key, api_secret, device_id = api_key.strip(), api_secret.strip(), device_id.strip()
    if not api_key or not api_secret:
        raise SetupError("Paste both the Access ID and the Access Secret")
    factory = cloud_factory or (tinytuya.Cloud if tinytuya else None)
    if factory is None:
        raise SetupError("The 'tinytuya' package is missing")
    try:
        cloud = factory(apiRegion=region, apiKey=api_key, apiSecret=api_secret,
                        apiDeviceID=device_id or None, configFile=os.devnull)
    except Exception as exc:
        raise SetupError(f"Could not reach Tuya cloud: {exc}") from exc
    if getattr(cloud, "error", None):
        raise SetupError(_cloud_error(cloud.error))
    try:
        devices = cloud.getdevices()
    except Exception as exc:
        raise SetupError(f"Could not read your devices: {exc}") from exc
    if not isinstance(devices, list):
        raise SetupError(_cloud_error(devices))
    if not devices:
        raise SetupError("Tuya cloud returned no devices: is your Smart Life account linked to this project?")
    return devices


def lights_in(devices: list[dict]) -> list[dict]:
    has_categories = any(d.get("category") for d in devices)
    return [d for d in devices if d.get("key") and (not has_categories or d.get("category") in LIGHT_CATEGORIES)]


def save_devices(path: str, devices: list[dict]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(devices, fh, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)  # it holds your bulbs' local keys
    except OSError:
        pass
