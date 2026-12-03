"""
System tray icon for StockAlert.

Provides system tray integration using PyQt6's QSystemTrayIcon.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QIcon, QCursor
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from stockalert.core.paths import get_bundled_assets_dir
from stockalert.i18n.translator import _

if TYPE_CHECKING:
    from stockalert.i18n.translator import Translator
    from stockalert.ui.main_window import MainWindow

logger = logging.getLogger(__name__)


class TrayIcon(QSystemTrayIcon):
    """System tray icon with context menu."""

    def __init__(
        self,
        main_window: MainWindow,
        icon_path: Path | None = None,
        translator: Translator | None = None,
        on_quit: Callable[[], None] | None = None,
        on_toggle_monitoring: Callable[[bool], None] | None = None,
    ) -> None:
        """Initialize the system tray icon.

        Args:
            main_window: Main application window
            icon_path: Path to icon file
            translator: Translator for i18n
            on_quit: Callback when quit is selected
            on_toggle_monitoring: Callback when monitoring is toggled
        """
        # Pass main_window as parent to ensure proper ownership
        super().__init__(main_window)
        self.main_window = main_window
        self.translator = translator
        self.on_quit = on_quit
        self.on_toggle_monitoring = on_toggle_monitoring

        self._monitoring_enabled = True
        self._ticker_count = 0

        # 1. Load branded icon from file
        self._icon = self._load_branded_icon(icon_path)
        self.setIcon(self._icon)
        self.setToolTip("AI StockAlert")

        # 2. Create menu with explicit ownership
        self._create_menu()

        # 3. Explicit activation handling
        self.activated.connect(self._on_activated)
        
        # 4. Make visible
        self.setVisible(True)
        self.show()  # Explicitly call show() as well
        
        # Debug: Check if system tray is available
        if self.isSystemTrayAvailable():
            logger.info("System tray IS available on this system")
        else:
            logger.warning("System tray is NOT available on this system!")
        
        if self.isVisible():
            logger.info("Tray icon reports it IS visible")
        else:
            logger.warning("Tray icon reports it is NOT visible!")
            
        logger.info("System tray icon initialized")

        # 5. Re-apply the icon shortly after launch. At Windows login the app
        # starts from the Startup folder (--tray) while Explorer's notification
        # area is still initializing, and the first registration can land as
        # an empty slot. Setting the icon again once the shell has settled
        # fills it in.
        for delay_ms in (3000, 15000):
            QTimer.singleShot(delay_ms, self._reapply_icon)

    def _reapply_icon(self) -> None:
        """Push the icon to the shell again (recovers a blank startup slot)."""
        self.setIcon(self._icon)
        if not self.isVisible():
            self.show()

    def _load_branded_icon(self, icon_path: Path | None = None) -> QIcon:
        """Load the branded tray icon.

        Prefers the multi-size .ico (16-256 px, all pre-rendered). The Windows
        tray wants a small native bitmap, and an SVG has to be rendered through
        Qt's SVG plugin when the shell first asks for it. At login that render
        can produce an empty icon. SVG remains the fallback.
        """
        assets_dir = get_bundled_assets_dir()

        ico_candidates = [icon_path] if icon_path else []
        ico_candidates.append(assets_dir / "stock_alert.ico")
        for ico_path in ico_candidates:
            if ico_path and ico_path.exists():
                icon = QIcon(str(ico_path))
                if not icon.availableSizes():
                    logger.warning(f"ICO at {ico_path} has no readable sizes")
                    continue
                logger.info(f"Loaded ICO tray icon from {ico_path}")
                return icon

        svg_path = assets_dir / "stock_trend.svg"
        if not svg_path.exists():
            # In frozen builds, SVG is under lib/stockalert/ui/assets/
            svg_path = assets_dir / "lib" / "stockalert" / "ui" / "assets" / "stock_trend.svg"
        if svg_path.exists():
            icon = QIcon(str(svg_path))
            if not icon.isNull():
                logger.info(f"Loaded SVG tray icon from {svg_path}")
                return icon

        logger.warning("No branded icon file found, using empty icon")
        return QIcon()

    def _create_menu(self) -> None:
        """Create the context menu with explicit ownership."""
        self.menu = QMenu()
        self.menu.setTitle("AI StockAlert")

        # Style the menu for dark theme consistency
        self.menu.setStyleSheet("""
            QMenu {
                background-color: #2d2d2d;
                color: white;
                border: 1px solid #555;
                padding: 4px;
            }
            QMenu::item {
                padding: 8px 24px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #FF6A3D;
            }
            QMenu::item:disabled {
                color: #888;
            }
            QMenu::separator {
                height: 1px;
                background-color: #555;
                margin: 4px 8px;
            }
        """)

        # App name header (bold, non-clickable)
        self.title_action = self.menu.addAction("AI StockAlert")
        self.title_action.setEnabled(False)
        # Make the title stand out with custom font
        font = self.title_action.font()
        font.setBold(True)
        self.title_action.setFont(font)

        self.menu.addSeparator()

        # Open/Show window
        self.show_action = self.menu.addAction(_("tray.menu.show"))
        self.show_action.triggered.connect(self._toggle_window)

        self.menu.addSeparator()

        # Status section (informational)
        self.status_action = self.menu.addAction("")
        self.status_action.setEnabled(False)

        self.market_action = self.menu.addAction("")
        self.market_action.setEnabled(False)

        self.menu.addSeparator()

        # Controls
        self.monitor_action = self.menu.addAction(_("tray.menu.stop_monitoring"))
        self.monitor_action.triggered.connect(self._toggle_monitoring)

        self.menu.addSeparator()

        # Exit
        self.exit_action = self.menu.addAction(_("tray.menu.exit"))
        self.exit_action.triggered.connect(self._on_exit)

        self.setContextMenu(self.menu)
        self._update_status_text()

    def _toggle_window(self) -> None:
        """Toggle main window visibility."""
        if self.main_window.isVisible():
            self.main_window.hide()
            self.show_action.setText(_("tray.menu.show"))
        else:
            self.main_window.showMaximized()
            self.main_window.raise_()
            self.main_window.activateWindow()
            self.show_action.setText(_("tray.menu.hide"))

    def _toggle_monitoring(self) -> None:
        """Toggle monitoring on/off."""
        self._monitoring_enabled = not self._monitoring_enabled
        self._update_status_text()

        if self.on_toggle_monitoring:
            self.on_toggle_monitoring(self._monitoring_enabled)

    def _reload_config(self) -> None:
        """Reload configuration."""
        if self.main_window.on_settings_changed:
            self.main_window.on_settings_changed()

    def _on_exit(self) -> None:
        """Handle exit request."""
        if self.on_quit:
            self.on_quit()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Handle tray icon activation."""
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._toggle_window()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            # Single click - show window
            if not self.main_window.isVisible():
                self._toggle_window()
        elif reason == QSystemTrayIcon.ActivationReason.Context:
            # On Windows, explicitly popup the context menu at cursor position
            if self.contextMenu():
                self.contextMenu().popup(QCursor.pos())

    def _update_status_text(self) -> None:
        """Update the status text in the menu."""
        self.status_action.setText(
            _("tray.menu.monitoring", count=self._ticker_count)
        )

        if self._monitoring_enabled:
            self.monitor_action.setText(_("tray.menu.stop_monitoring"))
            self.setToolTip("AI StockAlert - " + _("tray.tooltip.monitoring", count=self._ticker_count))
        else:
            self.monitor_action.setText(_("tray.menu.start_monitoring"))
            self.setToolTip("AI StockAlert - " + _("tray.tooltip.paused"))

    def set_monitoring_state(self, enabled: bool) -> None:
        """Set the monitoring state.

        Args:
            enabled: Whether monitoring is enabled
        """
        self._monitoring_enabled = enabled
        self._update_status_text()

    def set_ticker_count(self, count: int) -> None:
        """Set the number of monitored tickers.

        Args:
            count: Number of tickers
        """
        self._ticker_count = count
        self._update_status_text()

    def set_market_status(self, status: str) -> None:
        """Set the market status message.

        Args:
            status: Market status message
        """
        # Truncate if too long
        if len(status) > 25:
            status = status[:22] + "..."
        self.market_action.setText(_("tray.menu.market_status", status=status))

    def update_menu(self) -> None:
        """Update menu text after language change."""
        self.setToolTip("AI StockAlert")
        if self.main_window.isVisible():
            self.show_action.setText(_("tray.menu.hide"))
        else:
            self.show_action.setText(_("tray.menu.show"))
        self.exit_action.setText(_("tray.menu.exit"))
        self._update_status_text()
