"""Find, add and remove LED strips from the control panel, and remember them between runs."""

from __future__ import annotations

import itertools
import json
import logging
import os
import re
from dataclasses import asdict

from .strips import Strip, StripConfig, StripError, search

log = logging.getLogger("screen_sync.strips")


def load_strips(path: str) -> list[StripConfig]:
    try:
        with open(path, encoding="utf-8") as fh:
            return [StripConfig(str(s["address"]), str(s["model"]), str(s["name"])) for s in json.load(fh)]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, KeyError) as exc:
        log.warning("ignoring %s: %r", path, exc)
        return []


class StripSetup:
    """The panel's buttons for strips. Each method takes the panel's request and returns
    what to add to the reply; a StripError is shown to the user."""

    def __init__(self, engine, path: str, make_strips) -> None:
        self.engine = engine
        self.path = path
        self._make_strips = make_strips  # [StripConfig, ...] -> [Strip, ...] with their saved choices

    def _strips(self) -> list[Strip]:
        return [light for light in self.engine.bulbs if isinstance(light, Strip)]

    def _save(self) -> None:
        strips = [{"address": s.cfg.address, "model": s.cfg.model, "name": s.cfg.name} for s in self._strips()]
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(strips, fh, indent=2)
        os.replace(tmp, self.path)

    def search(self, _body: dict) -> dict:
        added = {s.cfg.address for s in self._strips()}
        nearby = [n for n in search() if n.address not in added]
        strips = [n.name for n in nearby if n.is_strip]
        log.info("Bluetooth search: %s, and %d other device(s)", ", ".join(strips) or "no strip", len(nearby) - len(strips))
        return {"nearby": [asdict(n) for n in nearby]}

    def add(self, body: dict) -> dict:
        address = str(body.get("address", ""))
        if not re.fullmatch(r"[0-9A-Fa-f:-]{11,40}", address):
            raise StripError("That isn't a Bluetooth address")
        strips = self._strips()
        if any(s.cfg.address == address for s in strips):
            raise StripError("This strip is already added")
        taken = {s.cfg.name for s in strips}
        name = next(n for i in itertools.count(1)
                    if (n := "LED strip" if i == 1 else f"LED strip {i}") not in taken)
        model = " ".join(str(body.get("name", "")).split())[:40]
        self.engine.set_bulbs([*self.engine.bulbs, *self._make_strips([StripConfig(address, model, name)])])
        self._save()
        log.info("[%s] added (%s)", name, model)
        return {"added": name}

    def remove(self, body: dict) -> dict:
        strip = self.engine.find_bulb(str(body.get("id", "")))
        if not isinstance(strip, Strip):
            raise StripError("There's no such strip")
        self.engine.set_bulbs([light for light in self.engine.bulbs if light is not strip])
        self._save()
        log.info("[%s] removed", strip.cfg.label)
        return {}
