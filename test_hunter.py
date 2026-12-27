import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

import hunter


def price(location, amount):
    return {"location": location, "price_monthly": {"gross": amount}}


def sample():
    return (
        {"locations": [{"name": "nbg1", "available": True},
                       {"name": "fsn1", "available": False},
                       {"name": "hel1", "available": True}],
         "prices": [price("nbg1", "10.10"), price("hel1", "15")]},
        {"currency": "EUR", "primary_ips": [
            {"type": "ipv4", "prices": [price("nbg1", "0.60"), price("hel1", "0.60")]}
        ]},
    )


class Tests(unittest.TestCase):
    def test_select_available_within_budget(self):
        spec, pricing = sample()
        self.assertEqual(hunter.candidates(spec, pricing, ["fsn1", "hel1", "nbg1"], Decimal(12)),
                         [("nbg1", Decimal("10.70"))])

    def test_missing_prices_fail_closed(self):
        spec, pricing = sample()
        pricing["primary_ips"][0]["prices"] = []
        self.assertEqual(hunter.candidates(spec, pricing, ["nbg1"], Decimal(12)), [])

    def test_wrong_currency(self):
        spec, pricing = sample()
        pricing["currency"] = "USD"
        with self.assertRaises(RuntimeError):
            hunter.candidates(spec, pricing, ["nbg1"], Decimal(12))

    def test_pending_marker_prevents_another_order(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / ".state"
            state.write_text("{}")
            with patch.object(hunter, "STATE", state), patch.dict(os.environ, {
                "HCLOUD_TOKEN": "fake", "TELEGRAM_BOT_TOKEN": "fake"
            }, clear=True), patch.object(hunter, "Hetzner") as cls:
                cls.return_value.by_name.return_value = None
                with self.assertRaises(RuntimeError):
                    hunter.run(SimpleNamespace(chat_id=False, test_telegram=False,
                                               provision=True, once=True))
                cls.return_value.post.assert_not_called()

    def test_existing_server_no_creation(self):
        with patch.dict(os.environ, {"HCLOUD_TOKEN": "fake", "TELEGRAM_BOT_TOKEN": "fake"},
                        clear=True), patch.object(hunter, "Hetzner") as cls, patch.object(hunter, "report") as report:
            cls.return_value.by_name.return_value = {"id": 1}
            hunter.run(SimpleNamespace(chat_id=False, test_telegram=False, provision=True, once=True))
            report.assert_called_once()
            cls.return_value.post.assert_not_called()

    def test_provision_success_and_stop(self):
        spec, pricing = sample()
        with tempfile.TemporaryDirectory() as d, patch.object(hunter, "STATE", Path(d) / ".state"), patch.dict(os.environ, {
            "HCLOUD_TOKEN": "fake", "TELEGRAM_BOT_TOKEN": "fake",
            "SSH_KEY_NAME": "key", "FIREWALL_NAME": "fw"
        }, clear=True), patch.object(hunter, "Hetzner") as cls, patch.object(hunter, "Telegram") as telegram, patch.object(hunter, "wait_action") as wait, patch.object(hunter, "report") as report:
            api = cls.return_value
            api.by_name.side_effect = lambda resource, name: {
                "servers": None, "ssh_keys": {"id": 11},
                "firewalls": {"id": 22}, "server_types": spec,
            }[resource]
            api.get.side_effect = [
                {"pricing": pricing}, {"server": {"id": 42}}
            ]
            api.post.return_value = {"action": {"id": 99}, "server": {"id": 42}}
            wait.return_value = {"status": "success"}
            hunter.run(SimpleNamespace(chat_id=False, test_telegram=False, provision=True, once=False))
            api.post.assert_called_once()
            payload = api.post.call_args.args[1]
            self.assertEqual(payload["location"], "nbg1")
            self.assertEqual(payload["ssh_keys"], [11])
            self.assertEqual(payload["firewalls"], [{"firewall": 22}])
            report.assert_called_once()

    def test_ambiguous_create_leaves_marker(self):
        spec, pricing = sample()
        with tempfile.TemporaryDirectory() as d, patch.object(hunter, "STATE", Path(d) / ".state"), patch.dict(os.environ, {
            "HCLOUD_TOKEN": "fake", "TELEGRAM_BOT_TOKEN": "fake",
            "SSH_KEY_NAME": "key", "FIREWALL_NAME": "fw"
        }, clear=True), patch.object(hunter, "Hetzner") as cls, patch.object(hunter, "Telegram"):
            api = cls.return_value
            api.by_name.side_effect = lambda resource, name: {
                "servers": None, "ssh_keys": {"id": 11},
                "firewalls": {"id": 22}, "server_types": spec,
            }[resource]
            api.get.return_value = {"pricing": pricing}
            api.post.side_effect = hunter.TransportError("timeout")
            with self.assertRaises(hunter.TransportError):
                hunter.run(SimpleNamespace(chat_id=False, test_telegram=False, provision=True, once=False))
            self.assertTrue(hunter.STATE.exists())
            api.post.assert_called_once()

    def test_read_only_never_creates(self):
        spec, pricing = sample()
        with patch.dict(os.environ, {"HCLOUD_TOKEN": "fake", "SSH_KEY_NAME": "key",
                        "FIREWALL_NAME": "fw"}, clear=True), patch.object(hunter, "Hetzner") as cls:
            api = cls.return_value
            api.by_name.side_effect = lambda resource, name: spec if resource == "server_types" else {"id": 1}
            api.get.return_value = {"pricing": pricing}
            hunter.run(SimpleNamespace(chat_id=False, test_telegram=False, provision=False, once=True))
            api.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
