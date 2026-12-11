# Hermes Zalo Platform

[Tiếng Việt](README.md) · **English**

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) platform plugin that connects an assistant to **Zalo**, the Vietnamese
messaging app. One package, several independent channels:

| Channel | Hermes platform key | Transport | Default |
|---|---|---|---|
| Zalo personal account | `zalo-user` | [`zca-js`](https://github.com/RFS-ADRENO/zca-js) in a Node.js sidecar | on once the account has logged in |
| Official Zalo Bot Platform | `zalo` | Bot HTTP API | off (`ZALO_BOT_ENABLED=true`) |
| Self-hosted chat app | `workchat` | HTTP / WebSocket, bring your own server | off (needs `WORKCHAT_URL` + `WORKCHAT_TOKEN`) |

> [!WARNING]
> **The personal-account channel is unofficial.** `zca-js` simulates the Zalo web client; Zalo does not support or endorse it. Using it
> may breach Zalo's terms, and Zalo can limit or **permanently lock the account at any time**. Use a dedicated account you can afford to
> lose, keep message volume human-like, and tell the people in your groups that an assistant reads them. This project is not affiliated with
> Zalo / VNG. If you need a supported channel, use the official Bot channel.

## What it does

- Receives and answers Zalo group and direct messages: text with native styling, images, files, video, voice, mentions, quotes, reactions,
  typing indicator.
- **Closed by default:** a group is answered only if it has an explicit Hermes `profile_routes` entry; a direct chat needs a route *and* an
  entry in `ZALO_USER_ALLOWED_DIRECT_CHATS`.
- Pre-LLM policy: rules decide, before any model call, whether a message is skipped, processed silently or answered.
- Per-group toolsets, group file guard, shared group context, reconnect and missed-message recovery.
- Optional, off until you create their config file: group monitoring, image + text merging, recovery after model outages, media capture,
  image batches.

Everything is described in [docs/REFERENCE.md](docs/REFERENCE.md); the official Bot channel in [docs/BOT-TRANSPORT.md](docs/BOT-TRANSPORT.md).

## Requirements

- Hermes Agent 0.22.x (the version this release was developed against; some features read Hermes internals, see "Version-sensitive" in
  the reference).
- Node.js 20+ and npm on the machine / container that runs the Hermes gateway.
- Python 3.11+ (the Hermes interpreter). `aiohttp` and `PyYAML` come with Hermes.

## Install

```bash
git clone https://github.com/bigdatacloud/hermes-zalo-platform.git "$HERMES_HOME/plugins/zalo-user"
cd "$HERMES_HOME/plugins/zalo-user"
npm ci --omit=dev --ignore-scripts
node scripts/patch-zca-bigint.js   # required: keeps 19-digit Zalo ids exact
```

`npm ci` without `--ignore-scripts` runs the same patch by itself. The patch refuses to touch an unknown `zca-js` version.

### 1. Log in

Enable the plugin in `$HERMES_HOME/config.yaml`:

```yaml
plugins:
  enabled: [zalo-user-platform]
```

Put `ZALO_USER_QR_LOGIN=true` in `$HERMES_HOME/.env` and restart the gateway. Scan `qr.png` (written next to the plugin) with the Zalo app
within about 180 seconds, then remove that line. The session is saved to `credentials.json` (mode 0600): **that file is the account** —
never commit or share it.

Keep exactly one listener per account: do not run the same account in a second gateway or bot. Zalo drops the older connection.

### 2. Find the chat ids

List the groups the account is in (read-only; it does not open a second listener):

```bash
cd "$HERMES_HOME/plugins/zalo-user/sidecar"
node ../scripts/quet_nhom_mot_lan.js
```

`id` is the group id, `ten` its name. For a **direct chat** the chat id is the other person's Zalo id; list the members of a group you share
with them and take their `uid`:

```bash
node ../scripts/thanh_vien_nhom.js "$PWD" 1000000000000000001
```

### 3. Allow the chats

In `$HERMES_HOME/config.yaml`:

```yaml
gateway:
  profile_routes:
    - {platform: zalo-user, chat_id: "1000000000000000001", profile: default}   # a group
    - {platform: zalo-user, chat_id: "1000000000000000002", profile: default}   # a direct chat
```

In `$HERMES_HOME/.env`:

```bash
ZALO_USER_ALLOWED_USERS=1000000000000000002         # who may talk to the assistant
ZALO_USER_ALLOWED_DIRECT_CHATS=1000000000000000002  # direct chats, closed by default
ZALO_USER_ALLOWED_UPLOAD_DIRS=/opt/data/outbox      # only files under here can be sent (recommended)
```

Quote the ids in YAML. Restart the gateway.

## Configure

| Setting | Meaning |
|---|---|
| `ZALO_USER_ALLOWED_USERS` / `ZALO_USER_ALLOW_ALL_USERS` | Who may talk to the assistant |
| `ZALO_USER_ALLOWED_DIRECT_CHATS` | Direct chats it may answer |
| `ZALO_USER_ALLOWED_UPLOAD_DIRS` | Folders whose files may be sent. Default: the whole Hermes data directory, minus files that look like secrets or databases — set it |
| `ZALO_USER_PRE_LLM_POLICY_FILE` | Ingress policy; start from `examples/pre-llm-policy.directed-only.json` (answer only when addressed) |
| `ZALO_USER_GROUP_CONTEXT` | `shared` (one conversation per group, default) or `per_user` |
| `ZALO_USER_HOME_CHANNEL` | Default chat for cron deliveries |
| `ZALO_CHAT_LOG_DB` | Local SQLite log of routed messages |
| `ZALO_CHAT_LOG_RETENTION_DAYS` | Log retention; off by default (messages are kept) |

The full list is in the reference. Sample config files end in `.mau` ("sample"); all ids in them are fake.

## Data and privacy

Messages of routed groups are written to a local SQLite file, including before the policy decides to ignore them. Group monitoring, if you
turn it on, also records groups the assistant does not answer. Nothing leaves the machine except through the model provider you configured
in Hermes and the optional media-capture endpoint. You are responsible for consent and for the personal-data law that applies to you.

## Commands that change other people's data

None of these run by themselves. The checks protect against a mistaken model, not a hostile one: anyone who can run commands in the gateway
container — **including an assistant that has a terminal tool** — can read the Zalo session and bypass them. Do not give a terminal to an
assistant that strangers can talk to.

| Command | Effect | What holds it back |
|---|---|---|
| `scripts/xoa_thanh_vien_mot_lan.js` | Removes group members | Off without `xoa-thanh-vien.json`; takes only a ticket code and asks your verifier command for the list; at most 30 per run; never the owner, deputies or itself; stops at the first error |
| `tools/thu-hoi-tin/thu_hoi_tin.py`, `scripts/thu_hoi_mot_lan.js` | Recalls the account's own messages | Only messages in the outbound ledger, at most 50 per run, age limit. A run without an approval code is **recorded with a warning, not blocked** |
| `scripts/tha_cam_xuc_mot_lan.js` | Adds reactions | At most 60 per run, names from the reaction table only |
| `tools/gui-zalo/gui_zalo.py` | Sends a message | Only to chats routed to the running profile; the group guard still applies |
| Send outbox folder (`<HERMES_HOME>/outbox/zalo-send`) | Sends messages and files, changes group avatars | Routed chats and the upload allowlist only; **whoever can write to the folder can send** |
| `skills/ghi/…/don_nhom.py` | Member clean-up skill | Ships switched off (`"bat": false`); config must be root-owned; needs a confirmation code |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| No `qr.png` | `ZALO_USER_QR_LOGIN=true` is missing, or an old `credentials.json` exists (a QR is only made when there is none) |
| QR expired | Restart the gateway to get a new one |
| The assistant stays silent in a group | No `profile_routes` entry for that id or a pre-LLM policy rule skips the message. With the log level at DEBUG, the gateway logs `dropping unrouted group chat` |
| Silent in a direct chat | It needs both a route and `ZALO_USER_ALLOWED_DIRECT_CHATS`, and the person in `ZALO_USER_ALLOWED_USERS` |
| `AUTH FAILURE — session expired/kicked` | Move `credentials.json` away, set `ZALO_USER_QR_LOGIN=true`, restart, scan again |
| `duplicate connection` | Another session took the account (Zalo Web / PC, a second gateway). Close it and restart; no new QR |
| `Cannot find module 'zca-js'` | Run the install commands again in the plugin folder |
| Ids end in wrong digits | Run `node scripts/patch-zca-bigint.js`, then restart |

`status.json` next to the plugin shows whether the listener is online.

## Upgrade

Read [CHANGELOG.md](CHANGELOG.md) and back up `credentials.json` and your own config files first (git ignores them, so `git pull` keeps them).

```bash
cd "$HERMES_HOME/plugins/zalo-user"
git pull --ff-only
npm ci --omit=dev --ignore-scripts
node scripts/patch-zca-bigint.js
```

Restart the gateway.

## Uninstall

1. Remove `zalo-user-platform` from `plugins.enabled` and the plugin's entries from `profile_routes`, then restart the gateway.
2. In the Zalo app, sign the account out of the other device.
3. Delete `$HERMES_HOME/plugins/zalo-user`, and the chat log (`ZALO_CHAT_LOG_DB`) if you no longer need it.

## Limits

- Personal Zalo only, plus the Bot Platform. **Not** Official Account (OA), see [docs/OA-MCP-NOTES.md](docs/OA-MCP-NOTES.md).
- Zalo has no message edit, so replies are not streamed.
- Zalo does not replay messages missed while disconnected; the plugin asks for old messages after reconnecting, within bounds.
- `zca-js` is pinned to 2.1.2. A change on Zalo's side can break the personal channel without notice.
- Code comments, logs and the bundled skills are in Vietnamese.

## Develop

```bash
npm ci && npm run check && npm test
pip install pytest aiohttp pyyaml openpyxl Pillow
HERMES_PY=python3 bash scripts/run-all-tests.sh "$PWD"
python -m pytest tests/test_bot_api.py tests/test_bot_adapter.py tests/test_bot_http.py --confcutdir=tests -q
```

Tests use fakes: no account, network or secret is needed. A few contract tests need a real Hermes install and skip themselves without it.
Run them on Linux. Security notes and how to report a problem: [SECURITY.md](SECURITY.md).

## License

MIT, see [LICENSE](LICENSE). Adapted third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Credits

Built on [`zca-js`](https://github.com/RFS-ADRENO/zca-js) (MIT). Parts are ported from [OpenClaw](https://github.com/openclaw/openclaw)'s `zalouser` extension
(MIT) and adapted from [`cuongdev/hermes-zalo-plugin`](https://github.com/cuongdev/hermes-zalo-plugin) (MIT). See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
