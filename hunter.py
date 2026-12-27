#!/usr/bin/env python3
"""One-shot Hetzner stock monitor and provisioner (Python 3.11+, stdlib only)."""
import argparse
import fcntl
import json
import logging
import os
import time
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LOG = logging.getLogger("hunter")
BASE = "https://api.hetzner.cloud/v1"
STATE = Path(".hunter-state.json")
LOCK = Path(".hunter.lock")


class APIError(RuntimeError):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(f"API error {status}: {code}")


class TransportError(RuntimeError):
    pass


def names(name, default):
    """Comma-separated setting as an ordered list without duplicates."""
    items = (item.strip() for item in os.getenv(name, default).split(","))
    return list(dict.fromkeys(item for item in items if item))


def required(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Set {name} in your .env file.")
    return value


def request(url, payload=None, headers=None):
    """Avoid logging URLs (Telegram tokens are part of the URL)."""
    data = None if payload is None else json.dumps(payload).encode()
    req = Request(url, data=data, headers={
        "Content-Type": "application/json", **(headers or {})
    })
    try:
        with urlopen(req, timeout=25) as response:
            result = json.load(response)
    except HTTPError as exc:
        try:
            body = json.load(exc)
            code = body.get("error", {}).get("code", "http_error")
        except (ValueError, AttributeError):
            code = "http_error"
        raise APIError(exc.code, code) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise TransportError("Network error or invalid API response.") from None
    if result.get("ok") is False:
        raise APIError(400, "telegram_rejected")
    return result


class Hetzner:
    def __init__(self, token):
        self.headers = {"Authorization": f"Bearer {token}"}

    def get(self, path, **params):
        query = "?" + urlencode(params) if params else ""
        return request(BASE + path + query, headers=self.headers)

    def post(self, path, payload):
        return request(BASE + path, payload, self.headers)

    def by_name(self, resource, name):
        items = self.get(f"/{resource}", name=name)[resource]
        return next((item for item in items if item["name"] == name), None)


class Telegram:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}"

    def chat_ids(self):
        updates = request(self.base + "/getUpdates")["result"]
        return sorted({
            item["message"]["chat"]["id"]
            for item in updates if "message" in item
            and item["message"]["chat"]["type"] == "private"
        })

    def send(self, message):
        request(self.base + "/sendMessage", {
            "chat_id": required("TELEGRAM_CHAT_ID"), "text": message
        })


def location_name(record):
    # The current API identifies the location by name.
    value = record.get("name", record.get("location"))
    return value.get("name") if isinstance(value, dict) else value


def money_at(prices, location):
    for price in prices:
        if location_name(price) == location:
            value = Decimal(str(price["price_monthly"]["gross"]))
            if not value.is_finite() or value < 0:
                raise RuntimeError("Invalid price in API.")
            return value
    return None


def candidates(server_type, pricing, preferences, limit):
    """Fail closed on unknown prices or unavailable location flags."""
    if pricing["currency"] != "EUR":
        raise RuntimeError("This configuration expects an EUR billing account.")
    ipv4 = next((p for p in pricing["primary_ips"] if p["type"] == "ipv4"), None)
    if ipv4 is None:
        raise RuntimeError("No IPv4 price in API. Refusing to provision.")
    rows = {location_name(r): r for r in server_type["locations"]}
    result = []
    for location in preferences:
        if rows.get(location, {}).get("available") is not True:
            LOG.info("%s: unavailable", location)
            continue
        server_price = money_at(server_type["prices"], location)
        ip_price = money_at(ipv4["prices"], location)
        if server_price is None or ip_price is None:
            LOG.warning("%s: missing price, skipping", location)
            continue
        total = server_price + ip_price
        LOG.info("%s: available at EUR %.2f/month incl. IPv4", location, total)
        if total <= limit:
            result.append((location, total))
        else:
            LOG.warning("%s: above budget, skipping", location)
    return result


def write_state(state):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(STATE)


def wait_action(api, action_id):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        action = api.get(f"/servers/actions/{action_id}")["action"]
        if action["status"] in ("success", "error"):
            return action
        time.sleep(3)
    raise RuntimeError("Creation action timed out; inspect Hetzner Console.")


def report(api, telegram, name, server, server_types, price=None):
    server_type = server["server_type"]["name"]
    if server_type not in server_types:
        raise RuntimeError("Existing server name belongs to a different type.")
    deadline = time.monotonic() + 180
    while server["status"] in ("initializing", "starting") and time.monotonic() < deadline:
        time.sleep(3)
        server = api.get(f"/servers/{server['id']}")["server"]
    if server["status"] != "running":
        raise RuntimeError(f"Server exists but is {server['status']}; inspect Console.")
    ip = server["public_net"]["ipv4"]["ip"]
    if not ip:
        raise RuntimeError("Server exists but has no public IPv4; inspect Console.")
    location = server.get("location") or server.get("datacenter", {}).get("location") or {}
    location = location.get("name", "unknown") if isinstance(location, dict) else location
    message = (
        f"Hetzner VPS ready!\n{name} ({server_type})\nLocation: {location}"
        f"\nServer ID: {server['id']}\nIPv4: {ip}\nSSH: ssh root@{ip}"
    )
    if price is not None:
        message += f"\nQuoted base price incl. IPv4: EUR {price:.2f}/month"
    # If notification fails, rerun: the fixed name prevents a second creation.
    LOG.info("%s", message)
    telegram.send(message)
    write_state({"status": "complete", "name": name, "server_id": server["id"]})


def run(args):
    telegram = Telegram(required("TELEGRAM_BOT_TOKEN")) if (
        args.chat_id or args.test_telegram or args.provision
    ) else None
    if args.chat_id:
        ids = telegram.chat_ids()
        print("Private chat IDs:", ", ".join(map(str, ids)) or "none; send /start then retry")
        return
    if args.test_telegram:
        telegram.send("Hetzner Hunter: Telegram notification test OK.")
        print("Telegram test sent.")
        return

    api = Hetzner(required("HCLOUD_TOKEN"))
    name = os.getenv("SERVER_NAME", "openclaw-01")
    server_types = names("SERVER_TYPE", "cx33")
    image = os.getenv("SERVER_IMAGE", "ubuntu-24.04")
    preferences = names("LOCATIONS", "nbg1,fsn1,hel1")
    limit = Decimal(os.getenv("MAX_MONTHLY_EUR", "12"))
    interval = int(os.getenv("POLL_SECONDS", "60"))
    if not server_types or not preferences or not limit.is_finite() or limit <= 0 or interval < 30:
        raise RuntimeError("Set server types, locations, positive budget and POLL_SECONDS >= 30.")

    if args.provision:
        # Use a fixed server name and refuse any duplicate on restart.
        existing = api.by_name("servers", name)
        if existing:
            report(api, telegram, name, existing, server_types)
            return
        if STATE.exists():
            raise RuntimeError(
                "Previous attempt recorded; no matching server found. "
                "Inspect Console (including Primary IPs), then remove .hunter-state.json "
                "only if certain no order is pending or fulfilled."
            )
    key = api.by_name("ssh_keys", required("SSH_KEY_NAME"))
    firewall = api.by_name("firewalls", required("FIREWALL_NAME"))
    if not key or not firewall:
        raise RuntimeError("SSH key or firewall not found in this project.")

    if args.provision:
        telegram.send(f"Hunter armed: {', '.join(server_types)}, {', '.join(preferences)}, "
                      f"base budget EUR {limit}/month incl. IPv4.")
    else:
        LOG.info("READ ONLY: no machines will be created.")

    while True:
        try:
            pricing = api.get("/pricing")["pricing"]
            # Type order wins over location order.
            choices = []
            for server_type in server_types:
                spec = api.by_name("server_types", server_type)
                if not spec:
                    raise RuntimeError(f"Unknown server type: {server_type}")
                LOG.info("Checking %s", server_type)
                choices += [(server_type, location, price) for location, price
                            in candidates(spec, pricing, preferences, limit)]
        except (TransportError, APIError) as exc:
            if isinstance(exc, APIError) and exc.status not in (429, 500, 502, 503, 504):
                raise
            if args.once:
                raise
            LOG.warning("Read failed: %s; retrying", exc)
            time.sleep(max(interval, 60))
            continue
        if args.provision:
            for server_type, location, price in choices:
                existing = api.by_name("servers", name)
                if existing:
                    report(api, telegram, name, existing, server_types)
                    return
                # Record intent BEFORE making a billable request. Never blindly
                # retry a create when its result is unknown (e.g. timeout).
                write_state({"status": "pending", "name": name,
                             "server_type": server_type, "location": location})
                payload = {
                    "name": name, "server_type": server_type, "image": image,
                    "location": location, "ssh_keys": [key["id"]],
                    "firewalls": [{"firewall": firewall["id"]}],
                    "public_net": {"enable_ipv4": True, "enable_ipv6": False},
                    "start_after_create": True, "labels": {"managed-by": "hetzner-hunter"},
                }
                try:
                    result = api.post("/servers", payload)
                except APIError as exc:
                    if exc.status == 412 and exc.code == "resource_unavailable":
                        LOG.info("%s in %s lost capacity before order; retrying later",
                                 server_type, location)
                        STATE.unlink()
                        continue
                    raise
                action = wait_action(api, result["action"]["id"])
                if action["status"] == "error":
                    code = (action.get("error") or {}).get("code")
                    if code == "resource_unavailable":
                        # Only retry if the failed server is actually gone.
                        if api.by_name("servers", name) is None:
                            STATE.unlink()
                            LOG.info("%s in %s failed placement; retrying later",
                                     server_type, location)
                            continue
                    raise RuntimeError(f"Creation action failed: {code}; inspect Console.")
                server = api.get(f"/servers/{result['server']['id']}")["server"]
                report(api, telegram, name, server, [server_type], price)
                return
        if args.once:
            return
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--chat-id", action="store_true")
    modes.add_argument("--test-telegram", action="store_true")
    modes.add_argument("--provision", action="store_true", help="Enable billable creation.")
    parser.add_argument("--once", action="store_true", help="Exit after one stock check.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        with LOCK.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(args)
    except BlockingIOError:
        LOG.error("Another hunter is running in this directory.")
        return 1
    except KeyboardInterrupt:
        LOG.info("Stopped.")
        return 130
    except (RuntimeError, ValueError, KeyError, TypeError, ArithmeticError, OSError) as exc:
        # No raw response bodies or credential-bearing URLs are logged.
        LOG.error("%s", exc)
        if args.provision:
            try:
                Telegram(required("TELEGRAM_BOT_TOKEN")).send(
                    "Hunter stopped. Check local logs and Hetzner Console before restarting."
                )
            except Exception:
                LOG.warning("Could not send failure alert.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
