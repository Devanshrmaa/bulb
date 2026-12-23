"""A stand-in for Bluetooth with LED strips in range, to try the strip code without either.

``FakeBluetooth`` takes the place of the ``bleak`` package. It has just the parts that
screen_sync.strips uses, and test_strips checks those against the real package.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from bleak import exc

FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
FFF3 = "0000fff3-0000-1000-8000-00805f9b34fb"
FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"


class FakeStrip:
    """Obeys the 9-byte commands like a MELK or ELK-BLEDOM strip."""

    def __init__(self, address="AA:BB:CC:00:11:22", name="MELK-OA21   CD", *, signal=-50, services=(),
                 port=FFF3, properties=("write", "write-without-response"), confirms=True):
        self.address, self.name, self.signal, self.services = address, name, signal, list(services)
        self.port, self.properties, self.confirms = port, list(properties), confirms
        self.in_range = True
        self.connected = False
        self.drop_next = False     # lose the connection at the next command
        self.commands = []         # (when, the 9 bytes, was it to be confirmed)
        self.power, self.brightness, self.clock = None, None, None
        self.colours = []          # (when, the light each LED gives as (r, g, b), 0..255)

    def obey(self, command: bytes, response: bool) -> None:
        self.commands.append((time.monotonic(), command, response))
        if len(command) != 9 or command[0] != 0x7E or command[8] != 0xEF:
            raise AssertionError(f"not a strip command: {command.hex()}")
        if command[2] == 0x05 and command[3] == 0x03:
            self.colours.append((time.monotonic(), tuple(command[4:7])))
        elif command[2] == 0x04:
            self.power = command[3] == 0xF0
        elif command[2] == 0x01:
            self.brightness = command[3]
        elif command[2] == 0x83:
            self.clock = tuple(command[3:7])
        else:
            raise AssertionError(f"unknown command: {command.hex()}")


class FakeBluetooth:
    exc = exc

    def __init__(self, *strips: FakeStrip, broken: Exception | None = None):
        self.strips = list(strips)
        self.broken = broken  # what using Bluetooth at all raises, like when it's off
        self.search_takes = 0.05  # seconds
        self.scans = self.connects = 0
        bluetooth = self

        class BleakScanner:
            @classmethod
            async def _scan(cls):
                bluetooth.scans += 1
                if bluetooth.broken:
                    raise bluetooth.broken
                await asyncio.sleep(bluetooth.search_takes)
                return [(SimpleNamespace(address=s.address, name=s.name, strip=s),
                         SimpleNamespace(local_name=s.name, rssi=s.signal, service_uuids=s.services))
                        for s in bluetooth.strips if s.in_range and not s.connected]

            @classmethod
            async def discover(cls, timeout=5.0, *, return_adv=False):
                assert return_adv
                return {device.address: (device, adv) for device, adv in await cls._scan()}

            @classmethod
            async def find_device_by_address(cls, device_identifier, timeout=10.0):
                for device, _ in await cls._scan():
                    if device.address.lower() == device_identifier.lower():
                        return device
                await asyncio.sleep(timeout)
                return None

        class BleakClient:
            def __init__(self, address_or_ble_device, *, timeout=30.0):
                self.strip, self.timeout = address_or_ble_device.strip, timeout
                self.up = False

            async def connect(self):
                bluetooth.connects += 1
                if not self.strip.in_range or self.strip.connected:
                    await asyncio.sleep(self.timeout)
                    raise TimeoutError
                self.strip.connected = self.up = True
                self.port = SimpleNamespace(uuid=self.strip.port, properties=self.strip.properties)
                self.services = SimpleNamespace(characteristics={7: self.port})

            async def disconnect(self):
                if self.up:
                    self.strip.connected = self.up = False

            @property
            def is_connected(self):
                if self.up and not self.strip.in_range:
                    self.strip.connected = self.up = False
                return self.up

            async def write_gatt_char(self, char_specifier, data, response=None):
                assert char_specifier is self.port
                assert ("write" if response else "write-without-response") in self.strip.properties
                if self.strip.drop_next:
                    self.strip.drop_next = self.strip.connected = self.up = False
                if not self.up:
                    raise exc.BleakError("disconnected")
                self.strip.obey(bytes(data), response)
                if response and not self.strip.confirms:
                    await asyncio.sleep(3600)

        self.BleakScanner, self.BleakClient = BleakScanner, BleakClient
