# Hetzner Hunter
One-shot VPS watcher and provisioner using Hetzner's official Cloud API. Python 3.11+ on Linux or macOS; no third-party packages. Default is read-only. No API credentials included.

## Setup
1. At https://console.hetzner.cloud/ create a dedicated project and under Security > API tokens create a Read & Write token.
2. In Security > SSH keys, add your **public** SSH key as `hunter-ssh`. If necessary: `ssh-keygen -t ed25519 -C hunter`; use the contents of the resulting .pub file.
3. In the project's Firewalls section create `hunter-ssh-only`; allow inbound TCP port 22 only from your trusted public IP(s) or VPN egress subnet. Do not expose OpenClaw's gateway port. No outbound rules are needed for unrestricted outbound traffic.
4. Message https://t.me/BotFather with /newbot, copy the token, open your new bot and send /start.
5. Copy .env.example to .env, chmod 600 .env, then fill HCLOUD_TOKEN and TELEGRAM_BOT_TOKEN. Do not commit .env.
6. Find your chat ID and test notifications:

```sh
uv run --env-file .env hunter.py --chat-id
# Put your own private chat ID in TELEGRAM_CHAT_ID in .env.
uv run --env-file .env hunter.py --test-telegram
```

## Read only, then arm

```sh
uv run --env-file .env hunter.py --once
uv run --env-file .env hunter.py --provision
```

Or in Docker:

```sh
make docker-run                    # build, then poll read-only
make docker-run ARGS=--once        # single check
make docker-run ARGS=--provision   # billable
```

The project directory is mounted into the container, so host and container runs share `.env`, `.hunter.lock` and `.hunter-state.json`.

Default: CX33, Ubuntu 24.04, nbg1 then fsn1 then hel1, single IPv4, max €12/month quoted gross server + IPv4 base price, 60s poll. No backups, separate disks, or installation of OpenClaw. Usage-based charges and future price changes are not covered by the price guard. Change .env before arming if preferred. `SERVER_TYPE` accepts several types in order of preference, without spaces (`cx33,cx43`): every location is tried for the first type before the next type, the budget applies to all of them, and only one server is ever ordered. No live credentials are needed to run tests: `python3 -m unittest -v`.

Use an always-on machine and tmux or a service manager. If launching from your laptop, it must stay awake. Cancel with Ctrl+C; canceling during creation does not cancel a server order. A successful instance continues to incur charges until deleted.

After a success, Telegram reports the server ID and SSH command, then the hunter exits. The API flag is not a guarantee of placement. A definite stock rejection is retried; unknown create results stop the hunter and leave a local marker. On restart an existing matching server is reused and notified; otherwise the marker prevents another order. After checking the Hetzner console (including pending orders and Primary IPs), remove .hunter-state.json only if you intend to arm a new order and have confirmed the prior result. Do not run copies on different hosts or directories.

Tests are mocked; a live API dry-run should be your first real-world test.
