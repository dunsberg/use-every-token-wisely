"""Frameless, translucent, always-on-top main window for the usage monitor.

Features:
  - Frameless + translucent (frosted-glass) + always-on-top
  - Draggable anywhere on the widget; position saved to config
  - 5-minute auto refresh with a live MM:SS countdown
  - Right-click context menu: budgets, opacity, refresh now, quit
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QMouseEvent, QPainter, QPainterPath, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from providers.antigravity import AntigravityProvider
from providers.base import BaseProvider
from providers.claude import ClaudeProvider
from providers.codex import CodexProvider
from providers.kimi import KimiProvider
from providers.zcode import ZCodeProvider
from ui import styles
from ui.usage_card import ServiceCard

REFRESH_INTERVAL_SEC = 5 * 60  # 5 minutes
COUNTDOWN_TICK_MS = 1000


class FrostedFrame(QFrame):
    """A nearly-transparent rounded frame that paints its own frosted background.

    On Windows, QSS ``background-color`` on a frameless window renders as an
    opaque rectangle regardless of alpha. By overriding ``paintEvent`` and
    drawing a rounded rect with a very low-alpha fill + a subtle border, we get
    a true see-through frosted-glass panel.
    """

    def __init__(self, radius: int = 16, parent=None):
        super().__init__(parent)
        self._radius = radius
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        # Transparent so our paintEvent is the only source of background.
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0, 0))
        self.setPalette(pal)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(float(rect.x()), float(rect.y()),
                            float(rect.width()), float(rect.height()),
                            float(self._radius), float(self._radius))
        # Only draw the outline — no fill, fully transparent background.
        painter.setPen(QColor(255, 255, 255, 90))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


def _config_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config.json"


def load_config() -> dict:
    p = _config_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_config(cfg: dict) -> None:
    try:
        _config_path().write_text(
            json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


IS_MAC = sys.platform == "darwin"

# --- Autostart: cross-platform --------------------------------------------
_MAC_PLIST_NAME = "com.dunsberg.use-every-token-wisely.plist"


def _mac_launchagent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / _MAC_PLIST_NAME


def _win_startup_lnk_path() -> Path:
    return Path(os.path.expandvars(
        r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
    )) / "Use Every Token Wisely.lnk"


def _desktop_lnk_path() -> Path:
    if IS_MAC:
        return Path.home() / "Desktop" / "Use Every Token Wisely.command"
    return Path.home() / "Desktop" / "Use Every Token Wisely.lnk"


def is_autostart_enabled() -> bool:
    if IS_MAC:
        return _mac_launchagent_path().exists()
    return _win_startup_lnk_path().exists()


def set_autostart(enabled: bool) -> None:
    """Enable/disable boot launch — cross-platform."""
    if IS_MAC:
        _set_autostart_mac(enabled)
    else:
        _set_autostart_windows(enabled)


def _set_autostart_mac(enabled: bool) -> None:
    plist_path = _mac_launchagent_path()
    if enabled:
        project_dir = Path(__file__).resolve().parent.parent
        main_py = project_dir / "main.py"
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        plist_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.dunsberg.use-every-token-wisely</string>
    <key>ProgramArguments</key>
    <array>
        <string>{sys.executable}</string>
        <string>{main_py}</string>
    </array>
    <key>WorkingDirectory</key>
    <string>{project_dir}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/dev/null</string>
    <key>StandardErrorPath</key>
    <string>/dev/null</string>
</dict>
</plist>
"""
        plist_path.write_text(plist_content, encoding="utf-8")
    else:
        if plist_path.exists():
            plist_path.unlink()


def _set_autostart_windows(enabled: bool) -> None:
    startup = _win_startup_lnk_path()
    if enabled:
        desktop = _desktop_lnk_path()
        if desktop.exists():
            shutil.copy2(desktop, startup)
        else:
            try:
                project_dir = Path(__file__).resolve().parent.parent
                create_script = project_dir / "create_shortcut.py"
                import subprocess
                subprocess.run(
                    [sys.executable, str(create_script)],
                    capture_output=True, timeout=15,
                )
                if desktop.exists():
                    shutil.copy2(desktop, startup)
            except Exception:
                pass
    else:
        if startup.exists():
            startup.unlink()


class MainWindow(QMainWindow):
    def __init__(self, config: dict):
        super().__init__()
        self._config = config
        self._seconds_to_refresh = REFRESH_INTERVAL_SEC
        self._drag_offset: QPoint | None = None
        # Always-on-top is on by default; toggle lives in the right-click menu.
        self._always_on_top = bool(self._config.get("always_on_top", True))

        # Per-service budget config.
        budgets = self._config.get("budgets", {})

        self._providers: list[tuple[str, BaseProvider, ServiceCard]] = []
        for name, provider_cls in [
            ("Claude", ClaudeProvider),
            ("ChatGPT", CodexProvider),
            ("ZCode", ZCodeProvider),
            ("Kimi", KimiProvider),
            ("Antigravity", AntigravityProvider),
        ]:
            b = budgets.get(name, {})
            kwargs = {}
            if provider_cls is KimiProvider:
                kwargs["api_key"] = self._config.get("kimi_api_key", "")
            provider = provider_cls(
                budget_5h=b.get("5h"),
                budget_7d=b.get("7d"),
                **kwargs,
            )
            card = ServiceCard(name)
            self._providers.append((name, provider, card))

        self._setup_window()
        self._setup_timers()
        self.refresh_now()

    # ------------------------------------------------------------------ window
    def _window_flags(self) -> Qt.WindowType:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        return flags

    def _setup_window(self) -> None:
        self.setWindowFlags(self._window_flags())
        # Qt only sets WA_QuitOnClose for plain Qt.Window widgets — Tool
        # windows don't get it, so closing this window never emitted
        # lastWindowClosed and app.exec() ran forever as a zombie process
        # (which then held the single-instance lock and blocked relaunch).
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        opacity = self._config.get("opacity", 0.92)
        self.setWindowOpacity(float(opacity))
        # On macOS, frameless windows are opaque by default — we need
        # WA_TranslucentBackground so the FrostedFrame's rounded outline
        # is actually see-through. On Windows this causes rendering bugs.
        if IS_MAC:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        # Radius 8 matches Windows 11's DWM corner curve so the painted
        # outline hugs the system-rounded corners.
        root = FrostedFrame(radius=8)
        root.setStyleSheet(styles.WINDOW_QSS)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Service cards.
        for _name, _provider, card in self._providers:
            layout.addWidget(card)
            card.collapseChanged.connect(self._refit)

        container = QWidget()
        # Make the container transparent so only the FrostedFrame outline
        # is visible — without this, QMainWindow fills its rect with the
        # default widget background (dark on some Windows themes).
        container.setStyleSheet("background: transparent;")
        if IS_MAC:
            container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        cl = QVBoxLayout(container)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(root)
        self.setCentralWidget(container)

        self._root = root
        self.setFixedWidth(360)  # width fixed; height refits on content change
        # Initial refit is deferred to main.py after show(), so widgets have
        # real geometry before we measure them.

        # Restore position — clamp to available screen geometry to avoid
        # the widget landing off-screen on different display layouts.
        pos = self._config.get("position")
        if isinstance(pos, list) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
            screen = self.screen().availableGeometry()
            x = max(screen.left(), min(x, screen.right() - self.width()))
            y = max(screen.top(), min(y, screen.bottom() - self.height()))
            self.move(x, y)

        self._setup_tray_icon()

    def _refit(self) -> None:
        """Recalculate the window height to match current content.

        We measure the root frame's layout by iterating visible children and
        summing their heights + spacing, which is more reliable than sizeHint()
        (which caches stale values after visibility changes).
        """
        root = getattr(self, "_root", None)
        if root is None:
            return
        layout = root.layout()
        if layout is None:
            return

        margins = layout.contentsMargins()
        spacing = layout.spacing()
        total_h = margins.top() + margins.bottom()
        visible_count = 0
        for i in range(layout.count()):
            item = layout.itemAt(i)
            w = item.widget()
            if w is not None and w.isVisible():
                total_h += w.sizeHint().height()
                visible_count += 1
            elif item.layout() is not None:
                # Could be a sub-layout — estimate from minimumSize.
                total_h += item.sizeHint().height()
                visible_count += 1
        if visible_count > 1:
            total_h += spacing * (visible_count - 1)

        if total_h > 0:
            self.setFixedHeight(total_h)

    # ------------------------------------------------------------------ tray
    def _setup_tray_icon(self) -> None:
        """Create a system tray icon so the widget can be found after
        minimizing all windows."""
        icon_path = Path(__file__).resolve().parent.parent / "icon.ico"
        icon = QIcon()
        if icon_path.exists():
            icon = QIcon(str(icon_path))
        # Fallback: use standard style icon if .ico failed
        if icon.isNull():
            icon = QIcon.fromTheme(QIcon.ThemeIcon.ApplicationRun)
        if icon.isNull():
            # Last resort: create a simple colored icon programmatically
            from PySide6.QtGui import QPixmap, QPainter, QColor
            pm = QPixmap(32, 32)
            pm.fill(QColor(0, 0, 0, 0))
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor("#ffcc00"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(4, 4, 24, 24, 6, 6)
            painter.end()
            icon = QIcon(pm)

        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip("Use Every Token Wisely")
        self._tray.setVisible(True)
        # Show a balloon message so the user knows where the icon is.
        self._tray.showMessage(
            "Use Every Token Wisely",
            "Widget is running. Click this icon to show it.",
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

        # Tray menu
        tray_menu = QMenu()
        tray_menu.setStyleSheet(styles.WINDOW_QSS)

        show_action = QAction("Show widget", tray_menu)
        show_action.triggered.connect(self._show_from_tray)
        tray_menu.addAction(show_action)

        refresh_action = QAction("↻ Refresh now", tray_menu)
        refresh_action.triggered.connect(self.refresh_now)
        tray_menu.addAction(refresh_action)

        tray_menu.addSeparator()

        quit_action = QAction("✕ Quit", tray_menu)
        quit_action.triggered.connect(self.close)
        tray_menu.addAction(quit_action)

        self._tray.setContextMenu(tray_menu)
        # Double-click tray icon to show widget
        self._tray.activated.connect(self._on_tray_activated)

    def _show_from_tray(self) -> None:
        """Show and raise the widget window."""
        self.show()
        self.raise_()
        self.activateWindow()
        self._assert_on_top()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_from_tray()

    # ------------------------------------------------------------------ close
    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._config["position"] = [self.x(), self.y()]
        save_config(self._config)
        if hasattr(self, "_tray"):
            self._tray.hide()
        super().closeEvent(event)

    # ------------------------------------------------------------------ timers
    def _setup_timers(self) -> None:
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._on_refresh_tick)
        self._refresh_timer.start(COUNTDOWN_TICK_MS)

        # Periodically re-assert topmost — Windows loses it when other
        # windows are maximized or activated, and topmost windows can still
        # be covered by other topmost windows.
        self._topmost_timer = QTimer(self)
        self._topmost_timer.timeout.connect(self._assert_on_top)
        self._topmost_timer.start(5000)  # every 5 seconds

    def _on_refresh_tick(self) -> None:
        self._seconds_to_refresh -= 1
        if self._seconds_to_refresh <= 0:
            self.refresh_now()

    # ------------------------------------------------------------------ refresh
    def refresh_now(self) -> None:
        self._seconds_to_refresh = REFRESH_INTERVAL_SEC
        QApplication.processEvents()
        for _name, provider, card in self._providers:
            try:
                data = provider.fetch()
            except Exception as exc:  # noqa: BLE001 — keep widget alive
                from providers.base import UsageData  # noqa: F404

                data = UsageData(
                    service=_name, available=False, error=f"Error: {exc}"
                )
            card.update_data(data)
        self._refit()
        self._assert_on_top()

    # ------------------------------------------------------------------ always on top
    def _assert_on_top(self) -> None:
        """Force the window to the front of the topmost band (Windows).

        Qt's WindowStaysOnTopHint is unreliable on Windows — it gets lost
        when another window is maximized or activated. And calling
        SetWindowPos(HWND_TOPMOST) on a window that is ALREADY topmost is a
        no-op for ordering, so another topmost window covering us would
        stay in front forever. HWND_TOP is the fix: it moves the window to
        the front of its band without activating it (no focus stealing).
        """
        if not self._always_on_top:
            return
        if sys.platform != "win32":
            return
        # Skip while hidden (tray "Hide") — SWP_SHOWWINDOW would resurrect it.
        if not self.isVisible():
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            HWND_TOPMOST = -1
            HWND_TOP = 0
            GWL_EXSTYLE = -20
            WS_EX_TOPMOST = 0x00000008
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOACTIVATE = 0x0010
            SWP_SHOWWINDOW = 0x0040
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
            user32 = ctypes.windll.user32
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
                # Already topmost: just reclaim the front of the band.
                user32.SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0, flags)
            else:
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
        except Exception:
            pass

    def _drop_from_top(self) -> None:
        """Remove the OS-level topmost flag (Windows)."""
        if sys.platform != "win32" or not self.isVisible():
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            HWND_NOTOPMOST = -2
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOACTIVATE = 0x0010
            ctypes.windll.user32.SetWindowPos(
                hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        except Exception:
            pass

    def _set_always_on_top(self, enabled: bool) -> None:
        """Toggle always-on-top, persist the choice, apply it immediately."""
        self._always_on_top = enabled
        self._config["always_on_top"] = enabled
        save_config(self._config)
        # Rebuild the flags (setWindowFlags hides the window, so re-show),
        # then move the OS-level z-order in the right direction.
        self.setWindowFlags(self._window_flags())
        self.show()
        self._apply_round_corners()  # new HWND after setWindowFlags
        if enabled:
            self._assert_on_top()
        else:
            self._drop_from_top()

    def _apply_round_corners(self) -> None:
        """Ask DWM for system-rounded window corners (Windows 11+).

        The frosted outline is round, but the window rect itself is square,
        so the corner triangles still render. DWM masks them away with a
        proper anti-aliased curve — no translucent-window tricks needed.
        """
        if sys.platform != "win32":
            return
        try:
            if sys.getwindowsversion().build < 22000:
                return  # Windows 10: no DWM corner preference — keep square.
        except AttributeError:
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            DWMWCP_ROUND = 2
            pref = ctypes.c_int(DWMWCP_ROUND)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(pref),
                ctypes.sizeof(pref),
            )
        except Exception:
            pass

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        # Assert topmost + round corners shortly after show, once the HWND
        # is created.
        QTimer.singleShot(100, self._assert_on_top)
        QTimer.singleShot(100, self._apply_round_corners)

    # ------------------------------------------------------------------ drag
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self._config["position"] = [self.x(), self.y()]
            save_config(self._config)
            event.accept()

    # ------------------------------------------------------------------ menu
    def contextMenuEvent(self, event) -> None:  # type: ignore[override]
        menu = QMenu(self)
        menu.setStyleSheet(styles.WINDOW_QSS)

        refresh_action = QAction("↻ Refresh now", menu)
        refresh_action.triggered.connect(self.refresh_now)
        menu.addAction(refresh_action)

        # Hide the panel; bring it back via the tray icon (double-click or
        # tray menu → "Show widget").
        hide_action = QAction("─ Hide widget", menu)
        hide_action.triggered.connect(self.hide)
        menu.addAction(hide_action)

        menu.addSeparator()

        # Agent visibility toggles — checkbox shows expanded (✓) vs collapsed.
        for name, _provider, card in self._providers:
            act = QAction(name, menu)
            act.setCheckable(True)
            act.setChecked(not card.is_collapsed)
            act.triggered.connect(
                lambda checked=False, c=card: c.set_collapsed(not c.is_collapsed)
            )
            menu.addAction(act)

        menu.addSeparator()

        # Boot launch toggle
        autostart_action = QAction("🚀 Launch on startup", menu)
        autostart_action.setCheckable(True)
        autostart_action.setChecked(is_autostart_enabled())
        autostart_action.triggered.connect(
            lambda checked=False: set_autostart(autostart_action.isChecked())
        )
        menu.addAction(autostart_action)

        # Always-on-top toggle
        topmost_action = QAction("📌 Always on top", menu)
        topmost_action.setCheckable(True)
        topmost_action.setChecked(self._always_on_top)
        topmost_action.triggered.connect(
            lambda checked=False: self._set_always_on_top(topmost_action.isChecked())
        )
        menu.addAction(topmost_action)

        menu.addSeparator()

        about_action = QAction("ⓘ About", menu)
        about_action.triggered.connect(self._show_about)
        menu.addAction(about_action)

        quit_action = QAction("✕ Quit", menu)
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)

        menu.exec(event.globalPos())

    def _show_about(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        msg = QMessageBox(self)
        msg.setWindowTitle("About")
        msg.setText(
            "<h3 align='center'>⚡Use Every Token Wisely⚡</h3>"
            "<p align='center'>Real-time AI usage monitor for</p>"
            "<p align='center'><b>Claude · ChatGPT · ZCode · Kimi · Antigravity</b></p>"
            "<br>"
            "<p align='center'>github.com/dunsberg/use-every-token-wisely</p>"
            "<p align='center'><b>MIT License</b></p>"
        )
        msg.setStyleSheet(styles.WINDOW_QSS)
        msg.exec()

