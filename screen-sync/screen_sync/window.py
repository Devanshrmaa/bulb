"""The control panel in its own macOS window, so the app never sends you to a browser.

It shows the same local page in a WKWebView. A browser does a few things that a bare
web view doesn't: copy and paste shortcuts, alert() and confirm() pop-ups, and opening
links to other sites. Without them "Stop & exit" would do nothing and you couldn't
paste your Access ID, so this module provides them.

Everything here must run on the main thread (the menu-bar app's event loop).
"""

from __future__ import annotations

import functools
import logging
from urllib.parse import urlsplit

log = logging.getLogger("screen_sync.window")

_BACKGROUND = (0x0A / 255, 0x0A / 255, 0x0F / 255)  # --bg in panel.html, so opening it doesn't flash white
_REOPEN_EVENT = (int.from_bytes(b"aevt", "big"), int.from_bytes(b"rapp", "big"))


def available() -> bool:
    try:
        import AppKit
        import WebKit
    except Exception:  # not a Mac, or PyObjC's WebKit isn't installed
        return False
    return bool(AppKit and WebKit)


def is_inside(target: str, panel_url: str) -> bool:
    """Is this address part of the panel (or a blank page), rather than another site?"""
    t, p = urlsplit(target), urlsplit(panel_url)
    return t.scheme == "about" or (t.scheme, t.netloc) == (p.scheme, p.netloc)


def open_outside(url) -> None:
    """Open another site's page in the default browser."""
    from AppKit import NSWorkspace
    if url is not None and str(url.scheme()).lower() in ("http", "https"):
        NSWorkspace.sharedWorkspace().openURL_(url)


def ask(message: str, cancel: bool = False) -> bool:
    """A native pop-up. Returns False if the user pressed Cancel."""
    import AppKit
    alert = AppKit.NSAlert.alloc().init()
    alert.setMessageText_(message)
    alert.addButtonWithTitle_("OK")
    if cancel:
        alert.addButtonWithTitle_("Cancel")
    return alert.runModal() == AppKit.NSAlertFirstButtonReturn


@functools.lru_cache(maxsize=1)  # an Objective-C class can only be defined once
def _delegate_class():
    from Foundation import NSObject

    class AmbientSyncPanelDelegate(NSObject):
        """Answers the window's and the web view's questions for a PanelWindow (self.owner)."""

        def windowWillClose_(self, _notification):
            self.owner._closed()

        def handleReopen_withReplyEvent_(self, _event, _reply):
            self.owner.show()

        def webView_didFinishNavigation_(self, _view, _navigation):
            log.info("Control panel window is up")

        def webView_didFailProvisionalNavigation_withError_(self, _view, _navigation, error):
            self.owner._failed(str(error.localizedDescription()))

        def webViewWebContentProcessDidTerminate_(self, view):
            log.warning("macOS stopped the control panel's page; loading it again")
            view.reload()  # otherwise the window stays blank

        def webView_decidePolicyForNavigationAction_decisionHandler_(self, _view, action, decide):
            url = action.request().URL()
            inside = is_inside(str(url.absoluteString()), self.owner.url)
            decide(1 if inside else 0)  # WKNavigationActionPolicyAllow / Cancel
            if not inside:
                open_outside(url)

        def webView_runJavaScriptAlertPanelWithMessage_initiatedByFrame_completionHandler_(
                self, _view, message, _frame, reply):
            ask(str(message))
            reply()

        def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(
                self, _view, message, _frame, reply):
            reply(ask(str(message), cancel=True))

    return AmbientSyncPanelDelegate


def _build_menu():
    """The app's menus. Keyboard shortcuts such as Cmd-V only work if a menu item has them."""
    import AppKit
    bar = AppKit.NSMenu.alloc().init()
    for title, items in (
        ("Ambient Sync", (("Hide Ambient Sync", "hide:", "h"), None, ("Quit Ambient Sync", "terminate:", "q"))),
        ("Edit", (("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), None, ("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                  ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a"))),
        ("Window", (("Minimize", "performMiniaturize:", "m"), ("Close", "performClose:", "w"))),
    ):
        menu = AppKit.NSMenu.alloc().initWithTitle_(title)
        for item in items:
            menu.addItem_(AppKit.NSMenuItem.separatorItem() if item is None else
                          AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(*item))
        holder = AppKit.NSMenuItem.alloc().init()
        holder.setSubmenu_(menu)
        bar.addItem_(holder)
    return bar


class PanelWindow:
    """The control panel's window. Closing it leaves the app syncing in the menu bar."""

    def __init__(self, url: str, on_fail=None) -> None:
        self.url = url
        self.view = None
        self._on_fail = on_fail
        self._window = None
        self._delegate = None

    def show(self) -> None:
        import AppKit
        app = AppKit.NSApplication.sharedApplication()
        if self._window is None:
            self._create(app)
        # A Dock icon and menus while the window is open, like any other app.
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
        self._window.deminiaturize_(None)
        self._window.makeKeyAndOrderFront_(None)
        app.activateIgnoringOtherApps_(True)
        log.info("Showing the control panel window")

    def _create(self, app) -> None:
        import AppKit
        import WebKit
        from Foundation import NSURL, NSAppleEventManager, NSMakeRect, NSMakeSize, NSURLRequest

        delegate = _delegate_class().alloc().init()
        delegate.owner = self
        frame = NSMakeRect(0, 0, 1040, 800)
        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable)
        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, style, AppKit.NSBackingStoreBuffered, False)
        window.setTitle_("Ambient Sync")
        window.setReleasedWhenClosed_(False)  # we show the same window again later
        window.setContentMinSize_(NSMakeSize(420, 480))
        window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        window.setTitlebarAppearsTransparent_(True)
        window.setBackgroundColor_(AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*_BACKGROUND, 1.0))
        window.setDelegate_(delegate)
        window.center()
        window.setFrameAutosaveName_("ControlPanel")  # remember its size and place

        view = WebKit.WKWebView.alloc().initWithFrame_configuration_(
            frame, WebKit.WKWebViewConfiguration.alloc().init())
        view.setValue_forKey_(False, "drawsBackground")
        view.setNavigationDelegate_(delegate)
        view.setUIDelegate_(delegate)
        window.setContentView_(view)
        view.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.url)))

        app.setMainMenu_(_build_menu())
        # Opening the app again while it runs should bring the window back.
        NSAppleEventManager.sharedAppleEventManager().setEventHandler_andSelector_forEventClass_andEventID_(
            delegate, "handleReopen:withReplyEvent:", *_REOPEN_EVENT)
        self._window, self.view, self._delegate = window, view, delegate  # delegates aren't retained: keep it

    def _closed(self) -> None:
        import AppKit
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        log.info("Control panel window closed; still in the menu bar")

    def _failed(self, reason: str) -> None:
        log.warning("The control panel window could not load: %s", reason)
        if self._on_fail is not None:
            self._on_fail()
