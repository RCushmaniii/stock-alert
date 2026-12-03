"""
Alert and notification management for StockAlert.

Handles sending notifications via multiple channels:
- Windows toast notifications
- SMS (via the StockAlert backend)
- WhatsApp (via the StockAlert backend, which sends on Meta's Cloud API)
- Email (future)
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from windows_toasts import Toast, WindowsToaster

if TYPE_CHECKING:
    from stockalert.core.notification_service import NotificationService
    from stockalert.core.whatsapp_service import WhatsAppService
    from stockalert.i18n.translator import Translator

logger = logging.getLogger(__name__)


@dataclass
class AlertSettings:
    """Configuration for alert channels."""

    windows_enabled: bool = True
    windows_audio: bool = True
    sms_enabled: bool = False
    whatsapp_enabled: bool = False
    email_enabled: bool = False
    phone_number: str = ""
    email_address: str = ""
    # True while the cloud monitor is sending WhatsApp price alerts for this
    # user (last cloud sync succeeded). The desktop then skips its own
    # WhatsApp price alerts so each event produces one message, not two.
    whatsapp_via_cloud: bool = False

    @property
    def send_whatsapp_alerts(self) -> bool:
        """Whether this app should send WhatsApp price alerts itself."""
        return self.whatsapp_enabled and bool(self.phone_number) and not self.whatsapp_via_cloud


@dataclass
class PendingNotification:
    """A notification waiting to be retried."""

    title: str
    message: str
    symbol: str | None = None
    retry_count: int = 0
    next_retry_time: float = field(default_factory=time.time)
    max_retries: int = 3


class AlertManager:
    """Manages stock price alerts and multi-channel notifications."""

    APP_ID = "AI StockAlert"

    def __init__(
        self,
        icon_path: Path | None = None,
        translator: Translator | None = None,
        settings: AlertSettings | None = None,
    ) -> None:
        """Initialize the alert manager.

        Args:
            icon_path: Path to notification icon file
            translator: Translator for localized messages
            settings: Alert channel settings
        """
        self.icon_path = str(icon_path) if icon_path else None
        self.translator = translator
        self.settings = settings or AlertSettings()
        self._notifications_enabled = True
        self._whatsapp_service: WhatsAppService | None = None
        self._notification_service: NotificationService | None = None

        # Notification retry queue
        self._retry_queue: list[PendingNotification] = []
        self._retry_lock = threading.Lock()
        self._retry_thread: threading.Thread | None = None
        self._retry_running = False

        # Initialize notification services if SMS or WhatsApp enabled
        if self.settings.sms_enabled or self.settings.whatsapp_enabled:
            self._init_notification_services()

        # Start retry thread
        self._start_retry_thread()

    def _start_retry_thread(self) -> None:
        """Start the background retry thread."""
        if self._retry_thread and self._retry_thread.is_alive():
            return

        self._retry_running = True
        self._retry_thread = threading.Thread(target=self._retry_loop, daemon=True)
        self._retry_thread.start()

    def _stop_retry_thread(self) -> None:
        """Stop the background retry thread."""
        self._retry_running = False
        if self._retry_thread:
            self._retry_thread.join(timeout=2.0)

    def _retry_loop(self) -> None:
        """Background loop to retry failed notifications."""
        while self._retry_running:
            try:
                self._process_retry_queue()
            except Exception as e:
                logger.exception(f"Error in retry loop: {e}")
            time.sleep(5)  # Check every 5 seconds

    def _process_retry_queue(self) -> None:
        """Process pending notifications in the retry queue."""
        current_time = time.time()

        with self._retry_lock:
            # Find notifications ready to retry
            ready = [n for n in self._retry_queue if n.next_retry_time <= current_time]

            for notification in ready:
                self._retry_queue.remove(notification)

                # Attempt to send
                success = self._try_send_windows_notification(
                    notification.title,
                    notification.message,
                    notification.symbol,
                )

                if not success and notification.retry_count < notification.max_retries:
                    # Exponential backoff: 10s, 30s, 90s
                    delay = 10 * (3 ** notification.retry_count)
                    notification.retry_count += 1
                    notification.next_retry_time = current_time + delay
                    self._retry_queue.append(notification)
                    logger.debug(
                        f"Notification retry {notification.retry_count} scheduled "
                        f"in {delay}s: {notification.title}"
                    )
                elif not success:
                    logger.warning(
                        f"Notification dropped after {notification.max_retries} retries: "
                        f"{notification.title}"
                    )

    def _queue_for_retry(self, title: str, message: str, symbol: str | None = None) -> None:
        """Queue a failed notification for retry.

        Args:
            title: Notification title
            message: Notification message
            symbol: Optional stock symbol
        """
        with self._retry_lock:
            # Limit queue size to prevent memory issues
            if len(self._retry_queue) >= 20:
                logger.warning("Retry queue full, dropping oldest notification")
                self._retry_queue.pop(0)

            notification = PendingNotification(
                title=title,
                message=message,
                symbol=symbol,
                next_retry_time=time.time() + 10,  # First retry in 10 seconds
            )
            self._retry_queue.append(notification)
            logger.debug(f"Notification queued for retry: {title}")

    def _init_notification_services(self) -> None:
        """Initialize notification services for SMS/WhatsApp."""
        # Prefer the direct backend client, which sends the approved template
        try:
            from stockalert.core.whatsapp_service import WhatsAppService
            self._whatsapp_service = WhatsAppService()
            if self._whatsapp_service.is_configured:
                logger.info("WhatsApp service initialized for SMS/WhatsApp alerts")
            else:
                logger.debug("WhatsApp service not configured")
                self._whatsapp_service = None
        except Exception as e:
            logger.debug(f"WhatsApp service not available: {e}")
            self._whatsapp_service = None

        # Fall back to the shared notification service if that client is unavailable
        if not self._whatsapp_service or not self._whatsapp_service.whatsapp_available:
            try:
                from stockalert.core.notification_service import NotificationService
                self._notification_service = NotificationService()
                if self._notification_service.is_configured:
                    logger.info("Backend notification service initialized as fallback")
            except Exception as e:
                logger.debug(f"Backend notification service not available: {e}")
                self._notification_service = None

    def update_settings(self, settings: AlertSettings) -> None:
        """Update alert settings.

        Args:
            settings: New alert settings
        """
        self.settings = settings

        # Initialize notification services if needed
        if (settings.sms_enabled or settings.whatsapp_enabled):
            if not self._notification_service and not self._whatsapp_service:
                self._init_notification_services()

    def set_notifications_enabled(self, enabled: bool) -> None:
        """Enable or disable all notifications."""
        self._notifications_enabled = enabled
        logger.info(f"Notifications {'enabled' if enabled else 'disabled'}")

    def _get_text(self, key: str, **kwargs: str | float) -> str:
        """Get translated text or fall back to key."""
        if self.translator:
            return self.translator.get(key, **kwargs)
        return key

    def send_high_alert(
        self,
        symbol: str,
        name: str,  # noqa: ARG002 - reserved for future use
        price: float,
        threshold: float,
    ) -> None:
        """Send a high threshold alert notification.

        Args:
            symbol: Stock ticker symbol
            name: Stock display name
            price: Current price that triggered alert
            threshold: Threshold that was crossed
        """
        if not self._notifications_enabled:
            return

        # Get translated strings
        app_title = self._get_text("alerts.app_title")
        crossed = self._get_text("alerts.crossed_above")
        current = self._get_text("alerts.current")
        thresh = self._get_text("alerts.threshold")

        # Clean, concise format for Windows
        windows_message = f"{symbol} {crossed}\n{current} ${price:.2f}  {thresh} ${threshold:.2f}"

        # WhatsApp template variables for approved template:
        # {{1}} = symbol, {{2}} = price, {{3}} = direction, {{4}} = threshold
        whatsapp_vars = {
            "1": symbol,
            "2": f"{price:.2f}",
            "3": "above",
            "4": f"{threshold:.2f}",
        }

        self._send_all_channels(
            title=app_title,
            message=windows_message,
            symbol=symbol,
            whatsapp_template_vars=whatsapp_vars,
        )

    def send_low_alert(
        self,
        symbol: str,
        name: str,  # noqa: ARG002 - reserved for future use
        price: float,
        threshold: float,
    ) -> None:
        """Send a low threshold alert notification.

        Args:
            symbol: Stock ticker symbol
            name: Stock display name
            price: Current price that triggered alert
            threshold: Threshold that was crossed
        """
        if not self._notifications_enabled:
            return

        # Get translated strings
        app_title = self._get_text("alerts.app_title")
        crossed = self._get_text("alerts.crossed_below")
        current = self._get_text("alerts.current")
        thresh = self._get_text("alerts.threshold")

        # Clean, concise format for Windows
        windows_message = f"{symbol} {crossed}\n{current} ${price:.2f}  {thresh} ${threshold:.2f}"

        # WhatsApp template variables for approved template:
        # {{1}} = symbol, {{2}} = price, {{3}} = direction, {{4}} = threshold
        whatsapp_vars = {
            "1": symbol,
            "2": f"{price:.2f}",
            "3": "below",
            "4": f"{threshold:.2f}",
        }

        self._send_all_channels(
            title=app_title,
            message=windows_message,
            symbol=symbol,
            whatsapp_template_vars=whatsapp_vars,
        )

    def send_consolidated_alert(self, alerts: list) -> None:
        """Send a single consolidated notification for multiple alerts.

        Args:
            alerts: List of PendingAlert objects from monitor
        """
        if not self._notifications_enabled or not alerts:
            return

        # Get translated strings
        app_title = self._get_text("alerts.app_title")

        # Build consolidated message
        if len(alerts) == 1:
            # Single alert - use traditional format
            alert = alerts[0]
            windows_message = (
                f"{alert.symbol} {self._direction_text(alert)}\n"
                f"Current: ${alert.price:.2f}  Threshold: ${alert.threshold:.2f}"
            )
            # Single WhatsApp message
            whatsapp_vars = self._whatsapp_alert_vars(alert)
            self._send_all_channels(
                title=app_title,
                message=windows_message,
                symbol=alert.symbol,
                whatsapp_template_vars=whatsapp_vars,
            )
        else:
            # Multiple alerts - consolidated format
            title = f"{len(alerts)} Price Alerts"

            # Build Windows message
            lines = []
            for alert in alerts:
                arrow = "▲" if alert.alert_type == "high" else "▼"
                lines.append(
                    f"{arrow} {alert.symbol}: ${alert.price:.2f} "
                    f"({self._direction_text(alert)} ${alert.threshold:.2f})"
                )
            windows_message = "\n".join(lines)

            # Windows notification (consolidated)
            if self.settings.windows_enabled:
                self._send_windows_notification(title, windows_message)

            # WhatsApp - send individual template messages (templates can't be combined)
            if self.settings.send_whatsapp_alerts:
                for alert in alerts:
                    self._send_whatsapp(
                        f"*{app_title}*\n{alert.symbol} alert",
                        template_vars=self._whatsapp_alert_vars(alert),
                    )

    def _direction_text(self, alert: Any) -> str:
        """Localized direction phrase for a PendingAlert ("crossed below", "still below")."""
        side = "above" if alert.alert_type == "high" else "below"
        prefix = "still" if getattr(alert, "reminder", False) else "crossed"
        return self._get_text(f"alerts.{prefix}_{side}")

    @staticmethod
    def _whatsapp_alert_vars(alert: Any) -> dict[str, str]:
        """Template variables for the ``stock_price_alert`` WhatsApp template.

        The approved template is English and reads "...which is {{3}} the alert
        threshold of ${{4}}", so the weekly reminder passes "still below" in
        {{3}} and needs no separate template or Meta review.
        """
        direction = "above" if alert.alert_type == "high" else "below"
        if getattr(alert, "reminder", False):
            direction = f"still {direction}"
        return {
            "1": alert.symbol,
            "2": f"{alert.price:.2f}",
            "3": direction,
            "4": f"{alert.threshold:.2f}",
        }

    def send_info(self, title: str, message: str) -> None:
        """Send an informational notification.

        Args:
            title: Notification title
            message: Notification message
        """
        if not self._notifications_enabled:
            return

        # Info messages only go to Windows notifications
        self._send_windows_notification(title=title, message=message)

    def send_system_notification(self, title: str, message: str) -> None:
        """Send a system notification (always sent, ignores enabled flag).

        Used for critical system messages like auto-disabled tickers,
        config recovery, etc.

        Args:
            title: Notification title
            message: Notification message
        """
        # System notifications always go through, regardless of enabled flag
        self._send_windows_notification(title=title, message=message)

    def _send_all_channels(
        self,
        title: str,
        message: str,
        symbol: str | None = None,
        whatsapp_message: str | None = None,
        whatsapp_template_vars: dict | None = None,
    ) -> None:
        """Send notification to all enabled channels.

        Args:
            title: Notification title
            message: Notification message
            symbol: Optional stock symbol for action button
            whatsapp_message: Optional custom WhatsApp message format (fallback)
            whatsapp_template_vars: Template variables for WhatsApp Business API
        """
        # Windows notification
        if self.settings.windows_enabled:
            self._send_windows_notification(title, message, symbol)

        # SMS notification
        if self.settings.sms_enabled and self.settings.phone_number:
            self._send_sms(title, message)

        # WhatsApp notification
        if self.settings.send_whatsapp_alerts:
            self._send_whatsapp(
                whatsapp_message or f"*{title}*\n{message}",
                template_vars=whatsapp_template_vars,
            )

        # Email notification (future implementation)
        if self.settings.email_enabled and self.settings.email_address:
            self._send_email(title, message)

    def _send_windows_notification(
        self,
        title: str,
        message: str,
        symbol: str | None = None,
    ) -> None:
        """Send a Windows toast notification with retry on failure.

        Args:
            title: Notification title
            message: Notification message
            symbol: Optional stock symbol for action button
        """
        success = self._try_send_windows_notification(title, message, symbol)

        if not success:
            # Queue for retry
            self._queue_for_retry(title, message, symbol)

    def _try_send_windows_notification(
        self,
        title: str,
        message: str,
        symbol: str | None = None,
    ) -> bool:
        """Attempt to send a Windows toast notification.

        Args:
            title: Notification title
            message: Notification message
            symbol: Optional stock symbol for action button

        Returns:
            True if sent successfully, False otherwise
        """
        try:
            toaster = WindowsToaster(self.APP_ID)
            toast = Toast()
            toast.text_fields = [title, message]

            # Add action button to view chart
            if symbol:
                chart_url = f"https://finance.yahoo.com/quote/{symbol}"
                toast.launch_action = chart_url

            # Disable audio if setting is off
            if not self.settings.windows_audio:
                from windows_toasts import ToastAudio
                toast.audio = ToastAudio(silent=True)

            toaster.show_toast(toast)
            logger.debug(f"Windows notification sent: {title}")
            return True

        except Exception as e:
            logger.warning(f"Failed to send Windows notification: {e}")
            return False

    def _send_sms(self, title: str, message: str) -> None:
        """Send SMS notification via the StockAlert backend.

        Args:
            title: Alert title
            message: Alert message
        """
        if not self._whatsapp_service or not self._whatsapp_service.sms_available:
            logger.warning("SMS not available")
            return

        try:
            # Combine title and message for SMS
            sms_text = f"{title}\n{message}"
            success = self._whatsapp_service.send_sms(
                to_number=self.settings.phone_number,
                message=sms_text,
            )
            if success:
                logger.debug(f"SMS sent: {title}")
            else:
                logger.warning("SMS send returned False")
        except Exception as e:
            logger.exception(f"Failed to send SMS: {e}")

    def _send_whatsapp(self, message: str, template_vars: dict | None = None) -> None:
        """Send WhatsApp notification via the backend client, falling back to the notification service.

        Args:
            message: Formatted message to send (fallback if no template)
            template_vars: Template variables for WhatsApp Business API template
                          Format: {"1": "AAPL", "2": "182.50", "3": "above", "4": "180.00"}
        """
        # Prefer the direct backend client, which sends the approved template
        if self._whatsapp_service and self._whatsapp_service.whatsapp_available:
            try:
                success = self._whatsapp_service.send_whatsapp(
                    to_number=self.settings.phone_number,
                    message=message,
                    use_template=template_vars is not None,
                    template_variables=template_vars,
                )
                if success:
                    logger.debug("WhatsApp sent via the backend client")
                    return
                else:
                    logger.warning("Backend client send returned False")
            except Exception as e:
                logger.warning(f"Backend client failed, trying the notification service: {e}")

        # Fall back to backend API
        if self._notification_service and self._notification_service.is_configured:
            try:
                success, result = self._notification_service.send_whatsapp(
                    to_number=self.settings.phone_number,
                    message=message,
                )
                if success:
                    logger.debug(f"WhatsApp sent via backend API: {result}")
                    return
                else:
                    logger.warning(f"Backend API send failed: {result}")
            except Exception as e:
                logger.exception(f"Backend API also failed: {e}")

        logger.warning("WhatsApp not available - both send paths failed")

    def _send_email(self, title: str, message: str) -> None:
        """Send email notification (future implementation).

        Args:
            title: Alert title
            message: Alert message
        """
        # TODO: Implement email notifications
        logger.debug("Email notifications not yet implemented")

    def test_windows_notification(self) -> tuple[bool, str]:
        """Send a test Windows notification.

        Returns:
            Tuple of (success, message)
        """
        try:
            toaster = WindowsToaster(self.APP_ID)
            toast = Toast()
            toast.text_fields = [
                "StockAlert Test",
                "This is a test notification. If you see this, Windows notifications are working!",
            ]
            toaster.show_toast(toast)
            logger.info("Test Windows notification sent")
            return True, "Test notification sent successfully"

        except Exception as e:
            logger.exception(f"Failed to send test notification: {e}")
            return False, str(e)

    def test_whatsapp(self, phone_number: str) -> tuple[bool, str]:
        """Send a test WhatsApp message using the approved template.

        Args:
            phone_number: Phone number to send test to

        Returns:
            Tuple of (success, message)
        """
        if not phone_number:
            return False, "Phone number not configured"

        # Test using the approved template with sample data
        test_template_vars = {
            "1": "TEST",
            "2": "100.00",
            "3": "above",
            "4": "99.00",
        }

        # Initialize services if needed
        if not self._whatsapp_service and not self._notification_service:
            self._init_notification_services()

        # Prefer the direct backend client, which sends the approved template
        if self._whatsapp_service and self._whatsapp_service.whatsapp_available:
            try:
                logger.info(f"Testing WhatsApp via the backend client to {phone_number}")
                success = self._whatsapp_service.send_whatsapp(
                    to_number=phone_number,
                    message="Test alert",
                    use_template=True,
                    template_variables=test_template_vars,
                )
                if success:
                    logger.info(f"Test WhatsApp sent via the backend client to {phone_number}")
                    return True, "Test message sent successfully via WhatsApp"
                else:
                    logger.warning("Backend client send returned False")
                    return False, "Failed to send - check the StockAlert backend logs"
            except Exception as e:
                logger.warning(f"Backend client test exception: {e}")
                return False, str(e)

        # Fall back to backend API
        if self._notification_service and self._notification_service.is_configured:
            try:
                logger.info(f"Testing WhatsApp via backend API to {phone_number}")
                success, result = self._notification_service.send_whatsapp(
                    to_number=phone_number,
                    message="Test alert",
                )
                if success:
                    logger.info(f"Test WhatsApp sent via backend API to {phone_number}")
                    return True, "Test message sent successfully"
                else:
                    logger.warning(f"Backend API test failed: {result}")
                    return False, result
            except Exception as e:
                logger.warning(f"Backend API test exception: {e}")
                return False, str(e)

        return False, "WhatsApp not available - enter your StockAlert API key in Settings"
