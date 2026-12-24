# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe for "Ambient Sync.app". Build it with ./build.sh on a Mac.
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
sys.path.insert(0, ROOT)
from screen_sync import __version__  # noqa: E402

a = Analysis(
    [os.path.join(ROOT, "ambient.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "screen_sync", "panel.html"), "screen_sync")],
    hiddenimports=["rumps", "AppKit", "WebKit", "CoreBluetooth", "libdispatch", "Cryptodome.Cipher.AES"],
    # tinytuya prefers 'cryptography', but on Intel Macs pip builds it from
    # source against Homebrew's OpenSSL, which then fails to load inside the
    # bundle. PyCryptodomex is self-contained, so ship that instead.
    # mss.linux would bring along X11 libraries, which a Mac doesn't use.
    excludes=["tkinter", "matplotlib", "PIL", "pytest", "cryptography", "mss.linux"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Ambient Sync",
    console=False,
    argv_emulation=False,
    target_arch=os.environ.get("TARGET_ARCH"),  # not set: this Mac's own chip
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Ambient Sync")
app = BUNDLE(
    coll,
    name="Ambient Sync.app",
    icon=os.path.join(SPECPATH, "icon.png"),
    bundle_identifier="local.ambientsync.app",
    version=__version__,
    info_plist={
        "CFBundleDisplayName": "Ambient Sync",
        "CFBundleShortVersionString": __version__,
        "LSMinimumSystemVersion": "11.0",
        "LSUIElement": True,  # lives in the menu bar; the Dock icon shows only while the window is open
        "NSHighResolutionCapable": True,
        # macOS 15+ asks before an app talks to devices on your Wi-Fi.
        "NSLocalNetworkUsageDescription": "Ambient Sync sends colours to your smart bulbs on your home Wi-Fi.",
        # Without this one, macOS ends an app that uses Bluetooth.
        "NSBluetoothAlwaysUsageDescription": "Ambient Sync uses Bluetooth to send colours to your LED strip.",
        "NSAppleEventsUsageDescription": "Ambient Sync opens links in your browser.",
        # The window shows a page that the app itself serves on this Mac, over plain http.
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    },
)
