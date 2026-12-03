"""Tests for desktop -> cloud watchlist sync and the WhatsApp hand-off."""

from __future__ import annotations

import urllib.error
from unittest.mock import MagicMock, patch

from stockalert.core import cloud_sync
from stockalert.core.alert_manager import AlertManager, AlertSettings
from stockalert.core.monitor import PendingAlert
from stockalert.service import StockAlertService


def make_config(whatsapp: bool = True) -> MagicMock:
    config = MagicMock()
    config.get_tickers.return_value = [
        {
            "symbol": "alb",
            "name": "Albemarle",
            "low_threshold": 113.0,
            "high_threshold": 255.0,
            "enabled": True,
        },
        {
            "symbol": "RTX",
            "name": "",
            "low_threshold": 188.0,
            "high_threshold": 300.0,
            "enabled": False,
        },
    ]
    config.get.side_effect = lambda key, default=None: {
        "settings.alerts.whatsapp_enabled": whatsapp,
    }.get(key, default)
    return config


class TestPayload:
    def test_includes_disabled_tickers_and_whatsapp_flag(self) -> None:
        """Disabled tickers are sent too, so the cloud disables them rather than keep them."""
        payload = cloud_sync.build_payload(make_config(whatsapp=False))
        assert payload["whatsapp_enabled"] is False
        assert payload["watches"] == [
            {
                "symbol": "ALB",
                "name": "Albemarle",
                "low_threshold": 113.0,
                "high_threshold": 255.0,
                "enabled": True,
            },
            {
                "symbol": "RTX",
                "name": None,
                "low_threshold": 188.0,
                "high_threshold": 300.0,
                "enabled": False,
            },
        ]


class TestPush:
    def test_success(self) -> None:
        response = MagicMock()
        response.read.return_value = (
            b'{"ok": true, "watches": 2, "enabled": 1, "whatsapp_enabled": true}'
        )
        response.__enter__.return_value = response
        with patch("urllib.request.urlopen", return_value=response) as urlopen:
            assert cloud_sync.push_watchlist(make_config(), "t" * 43) is True
        request = urlopen.call_args.args[0]
        assert request.full_url == cloud_sync.SYNC_URL
        assert request.get_header("Authorization") == "Bearer " + "t" * 43

    def test_network_failure_returns_false(self) -> None:
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            assert cloud_sync.push_watchlist(make_config(), "t" * 43) is False


class TestTokenStorage:
    def test_fallback_file_round_trip(self, tmp_path, monkeypatch) -> None:
        """With keyring unusable, the token survives in the fallback file."""
        monkeypatch.setattr(cloud_sync, "get_app_data_dir", lambda: tmp_path)
        broken = MagicMock()
        broken.get_password.side_effect = RuntimeError("no backend")
        broken.set_password.side_effect = RuntimeError("no backend")
        with patch.dict("sys.modules", {"keyring": broken}):
            assert cloud_sync.get_sync_token() is None
            cloud_sync.set_sync_token("abc" * 15)
            assert cloud_sync.get_sync_token() == "abc" * 15


class TestWhatsAppHandOff:
    def test_desktop_sends_without_cloud(self) -> None:
        settings = AlertSettings(whatsapp_enabled=True, phone_number="+5213315590572")
        assert settings.send_whatsapp_alerts is True

    def test_desktop_silent_while_cloud_sends(self) -> None:
        settings = AlertSettings(
            whatsapp_enabled=True, phone_number="+5213315590572", whatsapp_via_cloud=True
        )
        assert settings.send_whatsapp_alerts is False

    def test_price_alert_skips_whatsapp_but_keeps_toast(self) -> None:
        manager = AlertManager.__new__(AlertManager)
        manager.settings = AlertSettings(
            windows_enabled=True,
            whatsapp_enabled=True,
            phone_number="+5213315590572",
            whatsapp_via_cloud=True,
        )
        manager._notifications_enabled = True
        manager.translator = None
        manager._send_windows_notification = MagicMock()
        manager._send_whatsapp = MagicMock()
        manager._send_email = MagicMock()
        manager._send_sms = MagicMock()

        alert = PendingAlert("ALB", "Albemarle", 83.0, 113.0, "low")
        manager.send_consolidated_alert([alert])
        manager.send_consolidated_alert([alert, PendingAlert("RTPPF", "Rio", 79.0, 85.01, "low")])

        assert manager._send_windows_notification.call_count == 2
        manager._send_whatsapp.assert_not_called()


class TestServiceSync:
    def test_sync_flips_whatsapp_sender(self) -> None:
        service = StockAlertService.__new__(StockAlertService)
        service.config_manager = make_config()
        service.config_manager.settings = {"alerts": {"whatsapp_enabled": True}}
        service._cloud_token = "t" * 43
        service._cloud_synced = False
        service._last_sync_attempt = 0.0
        service.alert_manager = MagicMock()

        with patch("stockalert.service.push_watchlist", return_value=True):
            service._sync_cloud()
        assert service._cloud_synced is True
        assert service.alert_manager.update_settings.call_args.args[0].whatsapp_via_cloud is True

        with patch("stockalert.service.push_watchlist", return_value=False):
            service._sync_cloud()
        assert service._cloud_synced is False
        assert service.alert_manager.update_settings.call_args.args[0].whatsapp_via_cloud is False

    def test_no_token_never_syncs(self) -> None:
        service = StockAlertService.__new__(StockAlertService)
        service._cloud_token = None
        service._cloud_synced = False
        with patch("stockalert.service.push_watchlist") as push:
            service._sync_cloud()
        push.assert_not_called()
