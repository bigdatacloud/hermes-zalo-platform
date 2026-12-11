# Security policy

*Báo lỗ hổng: dùng trang **Security → Report a vulnerability** của repo (viết tiếng Việt hoặc tiếng Anh đều được). Đừng đăng công khai mã đăng nhập, ảnh QR, ID chat hay nội dung tin nhắn.*

## Reporting a problem

Open a private report through the repository's **Security → Report a vulnerability** page. Do not post credentials, QR images, chat ids or
message logs in a public issue. If a `credentials.json` leaks, sign the account out of all devices in the Zalo app first.

## Secrets

Never commit or attach:

- `credentials.json`, cookies, IMEI or user agent session bundles;
- QR images or QR payloads;
- `.env`, OAuth codes/tokens, API keys or bot tokens;
- plaintext message dumps from private groups.

The repository `.gitignore` blocks the standard runtime paths. Before every push, inspect `git status` and run a credential-pattern scan.

## Runtime boundaries

- Keep exactly one active listener for each personal Zalo account.
- Keep the adapter fail-closed: only explicitly routed group IDs may reach Hermes. Direct chats require two independent controls: an exact `gateway.profile_routes` entry and the same ID in `ZALO_USER_ALLOWED_DIRECT_CHATS`.
- Job-folder typing (`ZALO_USER_TYPING_JOB_DIRS`) is a host-initiated signal with no content: only routed groups / allowlisted
  direct chats; jobs older than `ZALO_USER_TYPING_JOB_MAX_S`, dated in the future, over 64 KB or not regular files are ignored; files are
  opened with `O_NOFOLLOW|O_NONBLOCK` so a swapped symlink or FIFO cannot redirect or hang the scanner. `process_silent` denies typing for
  turns; job typing runs outside turns and is bounded by the routed-chat guard and the account-wide typing budget. Anyone who can write
  a job folder can show "typing" in a routed chat for at most that bound; a `status.json` writer can only suppress job typing.
- Treat prompt-level silence as defense in depth. Pre-LLM policy decides whether a model is called; the final adapter boundary must independently deny text, typing and attachments for `process_silent` turns.
- Treat a configured but invalid ingress policy as a startup validation failure. Never silently fall back to sending all traffic to a model.
- Consume `NO_REPLY`, `SILENT` and `SKIP` locally; never send sentinel text to Zalo.
- Keep `is_self` messages out of `handle_message()` to prevent response loops.
- Keep attachment paths under `ZALO_USER_ALLOWED_UPLOAD_DIRS`. Its default is the whole Hermes data directory: hidden files, `config.yaml`,
  credential / token files, keys and databases are refused by name, but narrow it to an outbox folder in production.
- Do not add generic zca-js passthrough, or further destructive group/account operations without a separate permission design and explicit approval.
- Zalo IDs are strings. Never convert them through JavaScript `Number`.

## Official Bot isolation

- Bot mode is explicit opt-in. Disable the old standalone Bot plugin before
  enabling the unified Bot transport; one token must have one listener.
- `zalo` routes and Bot DM allowlist never reuse `zalo-user` authorization.
- Bot Token authenticates in the request URL. Never log raw client exceptions,
  provider descriptions, request URLs, or unsanitized response bodies.
- Do not automatically retry ambiguous sends (timeout may follow delivery).
- Do not delete an existing webhook implicitly, or guess Telegram-style cursors.
- Unsupported local document/video/audio sending must fail without emitting a
  filesystem path. Never silently switch the sender to the personal account.

## Dependency upgrades

`zca-js` is pinned to `2.1.2`. Upgrade only after:

1. reviewing decoder/login/listener API changes;
2. confirming the bigint patch still applies or is no longer necessary;
3. running `npm run check && npm test`;
4. testing login, unmentioned capture, mention, reply, one-response-only and attachment delivery in a test group.
