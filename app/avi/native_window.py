"""macOS 原生桌面弹窗容器（NSWindow + 系统自带 WKWebView，零额外依赖）。

用于把「Brisa 偏好设置」与「首次引导」直接以桌面原生弹窗形式呈现在屏幕中央，
不跳转到浏览器、不占浏览器标签页，支持 Cmd+C/V/A/Z/W、Esc 关闭及外部链接自动转默认浏览器。
"""
from __future__ import annotations

import contextlib
import subprocess
from typing import Any

_WINDOWS: dict[str, dict[str, Any]] = {}
_MENU_INSTALLED = False
_WEBKIT_LOADED = False
_DISPATCHER: Any = None
_HOST_HANDLER_CLS: Any = None


def _ensure_webkit() -> tuple[Any, Any, Any] | None:
    """动态加载 macOS 系统内置 WebKit.framework，无需安装 pyobjc-framework-WebKit。"""
    global _WEBKIT_LOADED
    try:
        import Foundation
        import objc

        if not _WEBKIT_LOADED:
            bundle = Foundation.NSBundle.bundleWithPath_("/System/Library/Frameworks/WebKit.framework")
            if bundle is None or not bundle.load():
                return None
            _WEBKIT_LOADED = True
        wk_view = objc.lookUpClass("WKWebView")
        wk_cfg = objc.lookUpClass("WKWebViewConfiguration")
        wk_store = objc.lookUpClass("WKWebsiteDataStore")
        return wk_view, wk_cfg, wk_store
    except Exception:
        return None


def _ensure_edit_menu() -> None:
    """为菜单栏 Accessory 应用挂载隐形标准 Edit/Window 菜单，确保弹窗内 Cmd+C/V/X/A/Z/W 可用。"""
    global _MENU_INSTALLED
    if _MENU_INSTALLED:
        return
    try:
        import AppKit

        app = AppKit.NSApplication.sharedApplication()
        if app.mainMenu() is not None and app.mainMenu().numberOfItems() > 0:
            _MENU_INSTALLED = True
            return

        main_menu = AppKit.NSMenu.alloc().init()

        app_item = AppKit.NSMenuItem.alloc().init()
        main_menu.addItem_(app_item)
        app_sub = AppKit.NSMenu.alloc().init()
        app_sub.addItemWithTitle_action_keyEquivalent_("关闭窗口", "performClose:", "w")
        app_item.setSubmenu_(app_sub)

        edit_item = AppKit.NSMenuItem.alloc().init()
        main_menu.addItem_(edit_item)
        edit_sub = AppKit.NSMenu.alloc().initWithTitle_("Edit")
        for title, sel, key in (
            ("Undo", "undo:", "z"),
            ("Redo", "redo:", "Z"),
            ("Cut", "cut:", "x"),
            ("Copy", "copy:", "c"),
            ("Paste", "paste:", "v"),
            ("Select All", "selectAll:", "a"),
        ):
            edit_sub.addItemWithTitle_action_keyEquivalent_(title, sel, key)
        edit_item.setSubmenu_(edit_sub)

        app.setMainMenu_(main_menu)
        _MENU_INSTALLED = True
    except Exception:
        pass


def _get_host_handler_cls() -> Any:
    global _HOST_HANDLER_CLS
    if _HOST_HANDLER_CLS is not None:
        return _HOST_HANDLER_CLS
    import AppKit
    import Foundation
    import objc

    class _BrisaScriptMessageHandler(Foundation.NSObject):
        def initWithKey_(self, key):
            self = objc.super(_BrisaScriptMessageHandler, self).init()
            if self is None:
                return None
            self._win_key = str(key)
            return self

        def userContentController_didReceiveScriptMessage_(self, controller, message):
            try:
                body = str(message.body() or "").strip()
            except Exception:
                body = ""
            if body == "close":
                slot = _WINDOWS.get(self._win_key)
                if slot and slot.get("window") is not None:
                    with contextlib.suppress(Exception):
                        slot["window"].orderOut_(None)
            elif body.startswith("open:"):
                target = body[5:].strip()
                if target.startswith(("https://", "http://")):
                    with contextlib.suppress(Exception):
                        ns_url = Foundation.NSURL.URLWithString_(target)
                        if ns_url is not None:
                            AppKit.NSWorkspace.sharedWorkspace().openURL_(ns_url)

    _HOST_HANDLER_CLS = _BrisaScriptMessageHandler
    return _HOST_HANDLER_CLS


def _center_rect_on_active_screen(width: float, height: float) -> Any:
    import AppKit

    mouse = AppKit.NSEvent.mouseLocation()
    target_screen = None
    for sc in AppKit.NSScreen.screens() or []:
        f = sc.frame()
        if (
            f.origin.x <= mouse.x <= f.origin.x + f.size.width
            and f.origin.y <= mouse.y <= f.origin.y + f.size.height
        ):
            target_screen = sc
            break
    if target_screen is None:
        target_screen = AppKit.NSScreen.mainScreen()
    if target_screen is None:
        return AppKit.NSMakeRect(220, 180, width, height)
    vf = target_screen.visibleFrame()
    w = min(width, max(560.0, vf.size.width - 48.0))
    h = min(height, max(420.0, vf.size.height - 64.0))
    x = vf.origin.x + (vf.size.width - w) / 2.0
    y = vf.origin.y + (vf.size.height - h) / 2.0
    return AppKit.NSMakeRect(x, y, w, h)


def _open_on_main(
    *,
    key: str,
    url: str,
    title: str,
    width: int,
    height: int,
    min_width: int,
    min_height: int,
    fallback_browser: bool,
) -> bool:
    wk = _ensure_webkit()
    if wk is None:
        if fallback_browser:
            with contextlib.suppress(Exception):
                subprocess.Popen(["/usr/bin/open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return False

    try:
        import AppKit
        import Foundation

        WKWebView, WKWebViewConfiguration, WKWebsiteDataStore = wk
        _ensure_edit_menu()

        slot = _WINDOWS.get(key)
        if slot is None:
            rect = _center_rect_on_active_screen(float(width), float(height))
            style = (
                AppKit.NSWindowStyleMaskTitled
                | AppKit.NSWindowStyleMaskClosable
                | AppKit.NSWindowStyleMaskMiniaturizable
                | AppKit.NSWindowStyleMaskResizable
            )
            win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                rect,
                style,
                AppKit.NSBackingStoreBuffered,
                False,
            )
            win.setTitle_(title)
            win.setMinSize_(AppKit.NSMakeSize(float(min_width), float(min_height)))
            win.setReleasedWhenClosed_(False)
            win.setTitlebarAppearsTransparent_(True)
            win.setBackgroundColor_(
                AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.961, 0.961, 0.969, 1.0)
            )
            with contextlib.suppress(Exception):
                win.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorMoveToActiveSpace)

            cfg = WKWebViewConfiguration.alloc().init()
            with contextlib.suppress(Exception):
                cfg.setWebsiteDataStore_(WKWebsiteDataStore.nonPersistentDataStore())

            handler = _get_host_handler_cls().alloc().initWithKey_(key)
            with contextlib.suppress(Exception):
                cfg.userContentController().addScriptMessageHandler_name_(handler, "brisaHost")

            bounds = win.contentView().bounds()
            wv = WKWebView.alloc().initWithFrame_configuration_(bounds, cfg)
            wv.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
            with contextlib.suppress(Exception):
                wv.setValue_forKey_(False, "drawsBackground")
            win.contentView().addSubview_(wv)

            slot = {"window": win, "webview": wv, "handler": handler}
            _WINDOWS[key] = slot
        else:
            win = slot["window"]
            wv = slot["webview"]
            win.setTitle_(title)
            if not win.isVisible():
                rect = _center_rect_on_active_screen(float(width), float(height))
                win.setFrame_display_(rect, True)

        ns_url = Foundation.NSURL.URLWithString_(url)
        if ns_url is None:
            return False
        req = Foundation.NSURLRequest.requestWithURL_cachePolicy_timeoutInterval_(
            ns_url,
            Foundation.NSURLRequestReloadIgnoringLocalCacheData,
            15.0,
        )
        wv.loadRequest_(req)
        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        win.makeKeyAndOrderFront_(None)
        return True
    except Exception:
        if fallback_browser:
            with contextlib.suppress(Exception):
                subprocess.Popen(["/usr/bin/open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return False


def _get_dispatcher() -> Any:
    global _DISPATCHER
    if _DISPATCHER is not None:
        return _DISPATCHER
    import Foundation

    class _MainThreadDispatcher(Foundation.NSObject):
        def runPayload_(self, payload):
            if isinstance(payload, dict):
                _open_on_main(**payload)

    _DISPATCHER = _MainThreadDispatcher.alloc().init()
    return _DISPATCHER


def open_native_window(
    url: str,
    *,
    key: str = "settings",
    title: str = "Brisa 微风 · 偏好设置",
    width: int = 760,
    height: int = 540,
    min_width: int = 660,
    min_height: int = 460,
    fallback_browser: bool = True,
) -> bool:
    """在屏幕中央弹出原生 macOS 桌面窗口加载指定本地/局域网 URL（线程安全）。"""
    payload = {
        "key": key,
        "url": url,
        "title": title,
        "width": width,
        "height": height,
        "min_width": min_width,
        "min_height": min_height,
        "fallback_browser": fallback_browser,
    }
    try:
        import Foundation

        if Foundation.NSThread.isMainThread():
            return _open_on_main(**payload)
        disp = _get_dispatcher()
        disp.performSelectorOnMainThread_withObject_waitUntilDone_("runPayload:", payload, False)
        return True
    except Exception:
        if fallback_browser:
            with contextlib.suppress(Exception):
                subprocess.Popen(["/usr/bin/open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return False


def close_native_window(key: str = "settings") -> None:
    """关闭指定键名的原生桌面弹窗。"""
    slot = _WINDOWS.get(key)
    if slot and slot.get("window") is not None:
        with contextlib.suppress(Exception):
            slot["window"].orderOut_(None)
