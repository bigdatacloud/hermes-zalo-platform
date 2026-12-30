# Reference

Detailed behaviour of every feature. Start with the [README](../README.md) for installation.

Source comments, log lines and some file / key names are in Vietnamese; old Vietnamese names of files, environment variables and
config keys keep working next to the English ones.

## Features

- QR login with mode-0600 persisted credentials.
- Cookie reconnect, websocket retry, HTTP keepalive and bounded reconnect backoff.
- Exact Zalo IDs beyond JavaScript `2^53`, including the websocket decoder patch.
- Inbound message, mention and reply-quote normalization.
- Fail-closed routing: group chats require an exact Hermes `profile_routes` entry; direct messages require both a route and the same ID in `ZALO_USER_ALLOWED_DIRECT_CHATS`.
- Exact owner-DM routing without opening personal-account inbox access to other users.
- Optional per-source privileged toolsets for explicitly allowlisted owner DMs;
  group chats keep the normal restricted Zalo toolset even when routed to the
  same profile.
- Optional per-chat toolsets (`features/toolset_policy.py`, `chat-toolsets.json`): named bundles of Hermes toolsets + bare MCP server keys per chat_id,
  returned through `toolsets_for_source` so one profile can serve several groups with different tools. Missing file = profile default.
- Slash commands such as `/new` and `/sethome` remain deterministic gateway
  commands instead of being hidden behind the injected Zalo context prefix.
- Declarative pre-LLM ingress policy: skip irrelevant messages before `handle_message()` so they consume zero model tokens, or choose `process_silent`, `process_reply`, or backward-compatible `auto` per first-match rule.
- Deterministic platform-level speech gate: messages selected as `process_silent` can still run agent-side capture, but text, typing and attachments cannot leave the adapter.
- `NO_REPLY`, `SILENT` and `SKIP` sentinels are always consumed locally.
- Self-message observation for audit, while the Python adapter drops self messages to prevent loops.
- Metadata-only status audit: inbound text is represented by SHA-256, while outbound receipts retain exact string IDs, target chat/type and delivery kind without message content. Outbound telemetry is merged across the long-lived gateway sidecar and short-lived standalone senders so keepalive updates cannot erase receipts.
- Markdown converted to native Zalo text styles.
- Native typing indicator and local image/document/video/audio attachment delivery.
- Typing for host-side work after the LLM turn ends: `ZALO_USER_TYPING_JOB_DIRS` lists job folders; while a `<id>.json` job with a
  routed `chat_id` exists, one scheduler keeps the typing indicator alive in that chat (bounded by `ZALO_USER_TYPING_JOB_MAX_S`,
  quiet right after any outbound message recorded in `status.json`).
- Typing load guard for every typing tick: per-chat spacing `ZALO_USER_TYPING_MIN_GAP_S` (1.5) and an account-wide token bucket
  `ZALO_USER_TYPING_MAX_PER_S` (10/s); excess ticks are dropped, never queued.
- Typing only when the assistant is actually about to answer: a **group** turn that may speak
  (`process_reply`) but whose message does not address the assistant (`reply_expected is False` — no mention, no reply to the
  assistant, no implicit mention; e.g. `*-ambient-reply` rules where the model decides whether to answer) sends **no** typing while
  the model evaluates. The first real outbound message of that turn (text or file, not a reaction) means the turn has decided to
  speak, so typing resumes for the rest of the turn. Hermes already pauses typing right before the final answer, so a turn that
  answers with one message shows no typing at all — there is no earlier "about to answer" signal on a platform without message
  edits (no streaming), and the plugin adds no artificial delay. DMs, addressed group turns, internal events (Kanban wake, resumed
  turns), MediaBatch and host job typing are unchanged. One INFO line per held turn: `typing giữ — lượt nhóm chưa được gọi chat=…
  bỏ=<ticks dropped> …` (plus `typing mở …` when it resumes). `ZALO_USER_TYPING_UNADDRESSED=always` restores the old behaviour
  (read at plugin load). Test: `tests/test_typing_luot_chua_goi.py`, real Hermes: `tests/test_hermes_busy.py`.
- Upload path allowlist, cached/rate-limited group-info lookups and structured sidecar errors.
- Standalone cron delivery with numeric group-ID awareness.
- Optional passive group monitoring — read-only, off unless `group-monitor.json` (old name `giam-sat.json`) exists (see [Group monitoring](#group-monitoring-read-only-opt-in)).

## Files

- `adapter.py` — personal Hermes adapter and route enforcement.
- `bot_adapter.py` / `bot_api.py` — isolated official Bot adapter and sanitized HTTP boundary.
- `features/ingress_policy.py` — runtime-independent, validated pre-LLM policy engine (config file `ingress-policy.json`; the legacy name `pre-llm-policy.json` is still read).
- `features/toolset_policy.py` — per-chat toolset bundles (`chat-toolsets.json`, sample `chat-toolsets.json.mau`); `--check` (old: `--kiem`) cross-checks MCP keys against Hermes routes/profiles.
- `features/outbound_guard.py` — outbound group guard for the work-chat path (`group-guard.json`, same file and rules as the sidecar's `groupGuard`).
- `core/messages.py` — `message_kind` / `strip_media_paths`, the two pure message helpers every channel needs (used to live in `features/group_monitor.py`; that module re-exports them).
- `core/reactions.py` + `features/reactions.json` — reaction table (source) and its loader, shared by every channel without the Zalo sidecar.
- `ingress_policy.py`, `chat_toolsets.py`, `group_guard.py` at the plugin root are shims for the three modules above (ops scripts call them by path); they return the new module object.
- `examples/pre-llm-policy.directed-only.json` — zero-token ambient group preset.
- `examples/pre-llm-policy.capture-pipeline.json` — media-blocking and selective silent-processing example.
- `sidecar/sidecar.js` — zca-js lifecycle, normalization and outbound actions.
- `sidecar/markdown-to-zalo.js` — Markdown-to-Zalo style conversion: `**bold**`, `__underline__`, `~~strike~~`, `*italic*`, headings, tables → "▸" lines, and colour tags `[red]…[/red]` / `[orange]` / `[yellow]` / `[green]` (zca-js TextStyle; nest with `**` for bold red warnings). Unmatched or unknown tags stay as literal text.
- `sidecar/status-audit.js` — bounded, BigInt-safe outbound receipt history and cross-process merge.
- `sidecar/group-monitor.js` (old name `sidecar/giam-sat.js`, now a one-line stub) — read-only helpers for silent group monitoring: attachment block (`tep`) of inbound messages, group events, the send gate for monitor-only groups (reads `hieu-luc.json`), and the four read commands (`list_groups`, `group_info_batch`, `group_members`, `pending_members`).
- `features/group_monitor.py` — group-monitoring core (`GroupMonitor`, `GroupMonitorSource`, `MonitorLedger`, `parse_config`, `effective_sets`, `message_kind`): config loader, effective monitored set, SQLite ledger, scan coordinator and the one-shot-process send gate. Stdlib only (plus `core.settings`); imports no adapter. `giam_sat.py` at the root is a shim kept for callers that load it by path (old names are aliases).
- `group-monitor.json.mau` — placeholder sample of the monitoring config (fake IDs and paths; the real `group-monitor.json`, or its old name `giam-sat.json`, is never committed).
- `sidecar/zca-bigint.js` — shared core of the bigint decoder patch (used by `scripts/patch-zca-bigint.js`, `tests/bigint-patch.test.js` and a self-check when the sidecar connects).
- `scripts/patch-zca-bigint.js` — idempotent patch for zca-js 2.1.2 JSON decoding of large ids (websocket `encrypt=0` frames and group-event data, ESM and CJS builds; the sidecar loads the CJS build). `npm ci --ignore-scripts` skips it: run `node scripts/patch-zca-bigint.js` by hand afterwards.
- `features/reply_recovery.py` — recovery after model / gateway outages (0.12.0): config loader (`parse_config`, `load_file`), read-only classifier over Hermes `state.db` (`classify`), replay selection (`select_replays`). Stdlib only (plus `core.settings`); imports no adapter. `xu_ly_bu.py` at the root is a shim (old names are aliases).
- `features/contact_titles.py` — per-sender forms of address (`ContactTitles.title_for`; file `contact-titles.json`, old name `cach-goi.json`).
- `reply-recovery.json.mau` — placeholder sample of the recovery config (the real `reply-recovery.json`, or its old name `xu-ly-bu.json`, is never committed at the repo root).
- `features/image_text_merge.py` — merge a bare image with the same sender's follow-up text into ONE turn (0.13.0): config loader, the per-(chat, sender) hold buffer (`ImageTextMerger`, clock injected), merged-message and turn-text builders. Stdlib only; imports no adapter. Sample config `image-text-merge.json.mau` (the real `image-text-merge.json` is never committed at the repo root).
- `scripts/tin_chua_xu_ly.py` — read-only report of group messages not yet handled (same classifier as the adapter sweep; prints ids and counts, never message text).
- `plugin.yaml` / `__init__.py` — Hermes plugin registration.

## Pre-LLM ingress policy

Set `ZALO_USER_PRE_LLM_POLICY_FILE` to a JSON file. Rules are evaluated in order; the first match wins. If the variable is absent, the plugin uses `auto`: direct/mentioned/replied messages run with reply permission, while ambient group messages run silently for backward compatibility.

Actions:

| Action | Calls the model | May send text/typing/files |
|---|---:|---:|
| `skip` | No | No |
| `process_silent` | Yes | No |
| `process_reply` | Yes | Yes |
| `auto` | Directed: yes; ambient: yes | Directed only |

Supported predicates are `chat_ids`, `chat_types`, `sender_ids`, `directed`, `was_mentioned`, `implicit_mention`, `reply_to_self`, `has_media`, `has_text`, `text_regex`, and `message_kinds`. IDs are always strings. Unknown fields, invalid actions, unsupported versions, and invalid regular expressions fail validation instead of falling back open.

`message_kinds` (0.10.0) is a non-empty list drawn from `text`, `image`, `file`, `video`, `voice`, `sticker`, `card`, `link`, `other`; any other
value fails validation (a typo would otherwise never match and let photos through silently). The adapter classifies each inbound message
from the zca-js `msgType` through the single table `group_monitor.message_kind` (`chat.photo` / `chat.doodle` → `image`, `share.file` → `file`,
`chat.voice` → `voice`, `chat.video.msg` → `video`, …) and passes it as `message_kind`. `has_media` cannot separate these: it is true for
photos, files, voice notes and links alike. A caller that sends no `message_kind` (older callers, diagnostics) never matches a
`message_kinds` rule. Typical use — a group that may not have its photos read: `{"chat_ids": ["<id>"], "message_kinds": ["image"]}` →
`skip`, placed before the group's text rules; the chat log still records the photo (logging runs before the policy). Deploy
`features/ingress_policy.py` (and `adapter.py`) together with — or before — a policy that uses `message_kinds`: an older `ingress_policy.py`
rejects the predicate, `validate_config` fails, and the Zalo platform does not load.

**Photo / video sent as a file (0.11.0).** A `share.file` whose extension is an image format (`jpg`, `jpeg`, `png`, `webp`, `heic`,
`heif`, `gif`, `bmp`, `tif`, `tiff`, `avif`) is classified `image`; a video format (`mp4`, `mov`, `m4v`, `3gp`, `avi`, `mkv`, `webm`)
is classified `video`; any other file stays `file`. The extension comes from the sidecar's `tep.duoi` (zca-js `params.fileExt`, else the
file name), falling back to the first line of the text (the file name). zca-js gives no MIME type for inbound files, so classification is
by extension only. Only the policy's `message_kind` changes — the group-monitoring ledger (`group_monitor.message_kind`) still records the
message as a file, and `has_media` / `has_text` are unchanged (the file name still counts as text), so rules that do not use
`message_kinds` decide exactly as before.

**`strip_media` — answer the words, never the attachment (0.11.0).** A rule with action `process_reply`, `process_silent` or `auto` may
set `"strip_media": true` (rejected on `skip`; not a boolean = validation error). The turn then runs on the sender's **words only**:
the adapter removes every attachment URL of the message (`media[].url`, sidecar-clipped URL lines, the JSON dump of non-text content)
from the text the model sees, appends one line saying the attachment was not passed on (`[Tin kèm ảnh — … không đưa ảnh vào …]`),
hands `raw_message` over without `media` and with the cleaned text, and does not download a voice note. Fail-closed: if a prefix of at
least 16 characters of any media URL is still in the text after cleaning, the message is skipped (warning `strip_media could not
remove…`) instead of reaching the model. The `ingress decision` log line ends in ` strip_media=1` for such turns. Typical use — a group
whose photos must not be read but whose members may still tag the assistant on a photo:

```json
{"name": "g-anh-goi", "action": "process_reply", "strip_media": true,
 "when": {"chat_ids": ["<id>"], "chat_types": ["group"], "message_kinds": ["image", "video"], "directed": true, "has_text": true}},
{"name": "g-anh", "action": "skip", "when": {"chat_ids": ["<id>"], "chat_types": ["group"], "message_kinds": ["image", "video"]}}
```

placed before the group's text rules. A tagged photo / video (or one replying to the assistant) is answered from its caption; an
untagged one, with or without caption, is skipped.

A rule may also set `"react_allowed": true` (only with `process_silent` / `auto`): the turn stays silent, but the assistant may still drop an emoji reaction (see below). `process_reply` turns may always react; `skip` turns never run.

### Quote + tag when replying in a group (0.9.0)

A rule may also set `"reply_quote": true` and `"reply_tag": "sender" | "related" | "none"` (not on `skip`). On a turn that may speak in a
**group**, the first reply of the turn then quotes the message that opened the turn and starts with real Zalo tags of its sender
(`sender`) or of its sender plus the people tagged in it (`related`; never the assistant itself, at most 5, nobody the reply already tags
with a `<@UID:Name>` token). The run of tags at the head of that reply sits on its own line; the text starts the next line (0.13.1). Later replies of the turn, silent turns, DMs and sends outside a turn (cron) are untouched. The context block
gains `- tra_loi:` so the model does not repeat those tags. The sidecar remembers the raw data of the last 2,000 inbound messages (zca-js
builds the quote from it — content, type, sender, ids, ts); a message it no longer remembers, or one of another chat, is sent without a
quote and a warning. If Zalo rejects the quote / tag payload as data (not rate limit, not network / timeout), the message is resent once
without quote and tags.

### Reactions (0.8.0)

The assistant reacts to a message by writing a token in its reply: `<react:NAME:MESSAGE_ID>` (preferred — the context block carries `- message_id:` for every inbound message, and an explicit id stays correct when several messages arrive within one turn) reacts to that message of the same chat; the shorthand `<react:NAME>` reacts to the message that opened the current turn. Names come from `features/reactions.json` — the channel-neutral table read by the adapter core and by every channel (the Node sidecar reads its byte-identical copy `sidecar/cam-xuc.json`; a test keeps the two equal, and the adapter falls back to the copy only when `features/reactions.json` is absent) (default: Zalo's six quick reactions `like`, `heart`, `haha`, `wow`, `cry`, `angry`). The adapter strips the token, calls the sidecar `react` op (zca-js `addReaction`, needs both `msgId` and `cliMsgId`, remembered per chat for the last 2,000 inbound messages), and sends nothing when no text remains. At most 3 reactions per reply, one per (message, name). If the reaction surely did not land (unknown message, Zalo rejection) and no text remains, the table's `chu` emoji is sent as text instead; on timeout nothing is sent. Messages of other chats can never be reacted to. The sidecar also strips stray tokens from any text it sends.

For a mention-only assistant that spends zero model tokens on ambient group traffic, start with `examples/pre-llm-policy.directed-only.json`. For a separate deterministic capture pipeline, use `skip` for traffic captured externally and reserve `process_silent` only for messages that genuinely need agent tools or reasoning. The policy engine itself contains no organization-specific IDs, endpoints, or vocabulary.

## Relevant environment settings

| Variable | Default | Purpose |
|---|---:|---|
| `ZALO_USER_CRED_PATH` | plugin `credentials.json` | Saved session path |
| `ZALO_USER_QR_PATH` | plugin `qr.png` | QR output path |
| `ZALO_USER_STATUS_PATH` | plugin `status.json` | Metadata-only health audit |
| `ZALO_USER_PRE_LLM_POLICY_FILE` | unset (`auto`) | Validated JSON policy controlling whether the model runs |
| `ZALO_GIAM_SAT_FILE` | plugin `group-monitor.json` (old name `giam-sat.json` still read) | Passive group-monitoring config (see [Group monitoring](#group-monitoring-read-only-opt-in)); a missing file means no group is monitored |
| `ZALO_USER_PRIVILEGED_DIRECT_CHATS` | unset | Subset of allowed DMs eligible for elevated toolsets |
| `ZALO_USER_PRIVILEGED_TOOLSETS` | unset | Comma-separated toolsets exposed only to those DMs |
| `ZALO_USER_ALLOWED_UPLOAD_DIRS` | Hermes data root | Path-delimited attachment allowlist |
| `ZALO_USER_KEEPALIVE_INTERVAL_MS` | `60000` | HTTP keepalive cadence |
| `ZALO_USER_INFO_CACHE_TTL_MS` | `600000` | Info cache TTL |
| `ZALO_USER_INFO_MIN_INTERVAL_MS` | `1500` | Minimum uncached info-call gap |
| `ZALO_USER_RECONNECT_MAX_DELAY_MS` | `60000` | Ceiling of the cookie reconnect backoff (5 s × attempt). Non-auth failures retry forever; only real auth failures (401/403, kick 3000/3003) stop and ask for QR. |
| `ZALO_USER_LOGIN_RETRY_MS` | `120000` | Retry interval (min 30 s) after the saved cookie no longer logs in while reconnecting ("Đăng nhập thất bại", missing credentials). The sidecar emits `login_failed` once per streak (platform status `fatal` / `auth_failed`) and keeps retrying, so fresh credentials written to the credentials file are picked up without a restart. |
| `ZALO_USER_GROUP_CONTEXT` | `shared` | Group conversation context: `shared` = one session for the whole group (everyone sees the same thread of conversation), `per_user` = one session per member. Also `extra.group_context`. |
| `ZALO_USER_GROUP_CONTEXT_SHARED_CHATS` / `ZALO_USER_GROUP_CONTEXT_PER_USER_CHATS` | unset | Comma-separated group ids overriding the default (also `extra.group_context_overrides: {chat_id: shared\|per_user}`) |

### Settings for a particular deployment

Anything specific to one deployment lives in configuration, not in code:

| Variable | Default | Meaning |
|---|---|---|
| `CHAT_BRIDGE_DATA_ROOT` | `/opt/data` | Data root shared by every process in the Hermes container (not `HERMES_HOME`, which changes per profile) |
| `CHAT_BRIDGE_TEXTS_FILE` | unset | JSON `{"<key>": "<sentence>"}` replacing built-in sentences: `heartbeat_dm`, `error_group`, `delivery_failed`, `voice_fetch_failed`, `attachment_fetch_failed`. Placeholders such as `{phut}` must match; an invalid file or sentence falls back to the built-in one |
| `CHAT_BRIDGE_TOPICS_FILE` | unset | JSON `{"<topic>": ["keyword", ...]}` used to label work items extracted into the chat log |
| `ZALO_USER_ASSISTANT_NAME` / `WORKCHAT_ASSISTANT_NAME` | unset | Name shown in "reply to" lines; unset = a generic label |
| `CHAT_BRIDGE_MEDIA_CAPTURE_FILE` | `media-capture.json` next to the plugin | Media capture config; optional `log_file` / `dlq_file` keys rename its state files |

### Workchat platform (internal work chat app, opt-in)

A second, independent platform in the same plugin: platform key **`workchat`** (old key `chat-noibo`). It registers
only when both `WORKCHAT_URL` and `WORKCHAT_TOKEN` (or their old names) are set. Each channel registers in its own error boundary:
if the Zalo code fails to load, is removed or the account is banned, `workchat` still registers and works, and vice versa (one ERROR
line `<platform>: không nạp được … — <other> vẫn chạy`). A route left with `platform: chat-noibo` in `gateway.profile_routes` is
not received: one ERROR line `route platform 'chat-noibo' is obsolete — rename to 'workchat'`. Hermes sessions are keyed by
platform name, so a chat moved from `chat-noibo` to `workchat` starts a fresh session.

| New name | Old name (still read, one `deprecated env` WARNING per process) | Purpose |
|---|---|---|
| `WORKCHAT_URL` | `CHAT_NOIBO_URL` | Work chat server base URL |
| `WORKCHAT_TOKEN` | `CHAT_NOIBO_BOT_TOKEN` | Assistant key (secret; both names are declared `password: true` in `plugin.yaml`, and every name holding a value is listed in `required_env` so Hermes scrubs it from child processes — rename, do not keep both) |
| `WORKCHAT_HOME_CHANNEL` | `CHAT_NOIBO_HOME_CHANNEL` | Cron home chat_id (`ZALO_USER_HOME_CHANNEL` is not inherited) |
| `WORKCHAT_ALLOWED_USERS` + `WORKCHAT_ALLOW_ALL_USERS` | `CHAT_NOIBO_*`, then `ZALO_USER_*` (inherited, `inherited env` WARNING) | Hermes user allowlist, handed to Hermes by name. Each name: first prefix with a value; fail-closed: the allow-all switch is never taken from a less specific prefix than the list (a workchat list is never overridden by Zalo's open switch), and an explicit workchat value (even `false`) stops inheriting Zalo's switch |
| `WORKCHAT_ALLOWED_DIRECT_CHATS` | `CHAT_NOIBO_ALLOWED_DIRECT_CHATS` | DMs allowed on workchat (never read from Zalo) |
| `WORKCHAT_PRIVILEGED_DIRECT_CHATS` | `CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS`, then `ZALO_USER_PRIVILEGED_DIRECT_CHATS` (inherited) | Privileged DMs |
| `WORKCHAT_STATE_DIR` | `CHAT_NOIBO_STATE_DIR` | State dir, default `<HERMES_HOME>/workchat`; the gateway moves an existing `<HERMES_HOME>/chat-noibo` there once |
| `WORKCHAT_IDENTITY_MAP` | `CHAT_NOIBO_DOI_CHIEU` | Identity map path (default `identity-map.json`, old `doi-chieu.json`) |
| `WORKCHAT_ALLOWED_UPLOAD_DIRS`, `WORKCHAT_RECONCILE_S`, `WORKCHAT_PING_S`, `WORKCHAT_NEW_CONV_MAX_AGE_S`, `WORKCHAT_HERMES_CONFIG` | `CHAT_NOIBO_*` | Upload allowlist, reconcile / ping cadence, replay age, config path for `scripts/chuyen_nhom.py` |
| `GROUP_ADMIN_IDS`, `SELF_LISTEN`, `STATUS_PATH` with prefix `WORKCHAT_` | `CHAT_NOIBO_*`, then `ZALO_USER_*` (inherited) | As for Zalo |

When both a new name and its old name are set, the new one wins. An old name holding a DIFFERENT value then gets one WARNING per process,
`deprecated env <OLD> ignored (<NEW> set)` (names only, never values), because editing it changes nothing; the same value stays silent
. Config files behave alike: `deprecated file <OLD> ignored (<NEW>
exists)` when the new file and the old one are both on disk. The `ZALO_USER_*` names that workchat inherits (rows marked "inherited") are not old names (the Zalo channel still
reads them), so `WORKCHAT_<X>` next to a different `ZALO_USER_<X>` logs nothing.

Hermes reads `allowed_users_env`, `allow_all_env`, `cron_deliver_env_var` and `required_env` by the NAME the plugin registers (in a
multiplexed gateway through the profile's `.env` secret scope, not `os.environ`), so `register()` hands Hermes the name that is
actually set: the new name, else the old one.

#### Running a group on both platforms (twin groups)

A Zalo group and its copy in the work chat app run **in parallel**: the app conversation reuses the Zalo group's `chat_id`
(identity map `groups[<zalo chat id>] = <app conversation id>`), and the Hermes config has two routes with that same `chat_id`, one
`platform: zalo-user` and one `platform: workchat`, both to the same profile. Hermes keys sessions by platform, so the two stay
separate sessions; everything keyed by the group id (ingress policy, `chat-toolsets.json`, group guard, media capture, contact
titles, SOUL rules, approvals, schedules) applies to both without copying ids.

- Set up in two phases with `scripts/chuyen_nhom.py` (exit codes and checks in the script docstring), because the identity map
  hot-reloads while routes load only on a gateway restart: phase 1 `--song-song --zalo <id> --app <conv> --profile <p>` only adds the
  `workchat` route (idle until restart; the conversation keeps its old alias route); restart; phase 2 adds `--doi-chieu` and writes
  `groups[<id>]`, so from the next message the conversation carries the Zalo id into an already loaded route — no message is dropped.
  Then remove the old alias route in the same window (`--bo-song-song --app <conv>`). `--bo-song-song --zalo <id>` reverses (mapping
  first, route at the next restart). It refuses a profile different from the Zalo route's, a conversation or id already mapped elsewhere,
  removing a group that has no Zalo route any more (moved for good: use `--ve-zalo`), and moving / reverting (`--zalo … --app`,
  `--ve-zalo`) a group that is currently a twin (would create duplicate routes). `--nguoi` works in both phases. It warns when the
  profile has `platform_toolsets.zalo-user` / `display.platforms.zalo-user` but no `workchat` key (the app would get only the default
  `hermes-workchat` toolset) — fix that in the profile's config; the script never edits profile configs. The old alias mode
  (`--song-song --app <conv>`) remains for app-only conversations and refuses a conversation that is already in `groups`.
- The chat log stores the receiving platform (`zalo_messages.platform`, `zalo-user` for rows written before), under the shared
  group id: readers by group see both platforms. Reply recovery replays only messages of the platform it runs for.
- `tools/gui-zalo/gui_zalo.py --to <id>` sends to every platform that has a route for `<id>`, in parallel (results Zalo first); a partial delivery exits 0 with `mot_phan: true` + `loi`; see its docstring.
- Mentions: inbound tags carry UTF-16 `pos` / `len` (found from the server's `mention_tags` or the member display name), outbound
  tags send `mentions` as app user ids followed by `{user_id, text}` with the exact `@…` string of the sent text (older servers keep
  the ids and ignore the objects).

### Outbound deny list per platform (read but never send)

`outbound-deny.json` in the plugin root (or the path in `CHAT_OUTBOUND_DENY_FILE`) lists conversations that receive nothing from the
assistant on one platform — no text, files, reactions or typing — while inbound messages are still read and processed as usual:

```json
{"version": 1, "platforms": {"workchat": {"chat_ids": ["<chat_id or the platform's conversation id>"]}}}
```

- Enforced for `workchat` in the adapter (gateway replies, reactions, typing, files) and again in the transport's `request()`, which
  one-shot sends (`hermes send`, `gui_zalo.py`) also go through. `gui_zalo.py` drops a denied platform of a twin group before sending.
- Reloaded when the file changes; no restart. Missing file = nothing denied. A file broken after a good load keeps the last good list.
- A twin group shares one `chat_id` across platforms; the list is per platform, so the other platform keeps sending.
- Example: `examples/outbound-deny.example.json`.

### Group context (shared by default)

A Zalo group is one conversation: when one member asks and the assistant answers, another member quoting that answer must land in the
same context. Hermes isolates group sessions per participant when `group_sessions_per_user: true`, but treats a **thread** inside a
group as shared by all participants. The plugin therefore stamps a fixed `thread_id` (`nhom`) on shared groups — every gateway
path that derives a session key stays consistent, `user_id` is kept for authorization, and the gateway prefixes each message with
the sender name. Switching a group to `per_user` drops the thread id (one session per member, as before). Changing the mode starts
new sessions (old ones remain in the store). Consider `display.busy_input_mode: queue` on profiles whose groups are busy, so a
second member's message queues instead of interrupting the answer in progress.

Quoted messages: a quote of a photo / file has an empty `msg`; the sidecar now extracts the caption / file name from the quote
attachment (`attach_kind`, `attach_title`) and the adapter passes it as `[Ảnh] <caption>` in the reply context, names the quoted
author "trợ lý" when it is the bot, and adds `reply_to_message_id` to the system context block.

## Group monitoring (read-only, opt-in)

The personal account can silently *observe* groups that no Hermes profile answers. The feature is off unless `group-monitor.json` (or the old name `giam-sat.json`) exists next to the plugin (override the path with `ZALO_GIAM_SAT_FILE`; schema in `group-monitor.json.mau` and the docstring of `features/group_monitor.py`; every key is read in its English name and in the old Vietnamese one, both spellings of one key in a file is an error). Readers outside the plugin (the `danh-sach-nhom-zalo` / `don-nhom-zalo` skills) still read `giam-sat.json` with the old keys: keep that file and those keys until they are updated. The core knows no group, profile or directory: everything specific to a deployment lives in that file.

- **What is recorded** (per monitored group, in a local SQLite ledger under the configured `thu_muc`): group messages (text, type, attachment name/extension/size — never download URLs: JSON dumps of non-text content are dropped and every remaining `http(s)://…` becomes `[liên kết: <host>]`), group events (join requests, join, leave, member removed/blocked, admin changes, settings/name changes) and member lists. Direct messages are never recorded. The group list is scanned every `chu_ky_quet_gio` hours in batches of `lo_quet` groups; text is kept `giu_ngay` days, metadata longer; a group in `loai_tru`, or routed to a profile in `loai_tru_profile`, is deleted from the ledger — re-checked on every 60-second tick.
- **What is monitored**: `mac_dinh` `"bat"` (every scanned group) or `"tat"` (only `chi_gom`), minus `loai_tru`, groups smaller than `so_thanh_vien_toi_thieu`, groups the account has left, and groups routed to a profile listed in `loai_tru_profile`.
- **Phase 1 never sends.** The monitor uses read commands only (`list_groups`, `group_info_batch`, `group_members`, `pending_members`); it never adds, removes or approves members and never deletes messages. A group in scope without a `profile_routes` entry is *monitor-only* — including a group the account has left, so a short `list_groups` result can never lift the block. Every outbound path is refused in the adapter before the sidecar is called: reply, attachment, outbox and standalone one-shot send fail with `BLOCKED_BY_GIAM_SAT`; typing is dropped silently (returns `None`, log line only). The sidecar refuses again from `hieu-luc.json` (`send`, `send_attachment`, `typing`).
- **Failure behaviour**: missing file = nothing monitored, nothing blocked, nothing deleted, no monitoring warnings (behaviour identical to a build without the feature); a file that is broken at start = nothing monitored; a broken edit after a good load keeps the last good config; deleting the file after a good load stops monitoring. Warnings start with `Zalo-user: giám sát:`; each cause is logged at most once every 10 minutes. The per-attempt "blocked send" line has its own cap: at most one line per 60 seconds per chat and path. Edits to a valid file are picked up within about a minute — no restart; changing `profile_routes` or `ZALO_GIAM_SAT_FILE` needs a gateway restart.

## Complete chat log + recovery after outages (0.12.0)

Every routed message is logged at the transport, before the pre-LLM policy and before any model call, so a model or gateway failure never loses the log. Since 0.12.0 the log also keeps what is needed to process a message again:

- **`zalo_message_meta`** (separate table next to `zalo_messages`, same database; existing readers unchanged): the normalized message minus its text (`msg_type`, attachments `media[]`, `quote` with the quoted message ids, `mentions`, recovered flag), the pre-LLM decision (`quyet_dinh`, `luat`, `goi_llm`), `chi_ghi` (late recovered message that was only logged) and the replay counter (`bu_lan`, `bu_luc`).
- **Keep forever:** `chat-log.json` accepts `"giu_mai_mai": true` per group — the retention purge (`ZALO_CHAT_LOG_RETENTION_DAYS`, off by default) never deletes that group's messages, in any sink. A group entry without `db` now means "default sink" (declared only to set `giu_mai_mai`); unknown keys inside a group entry (except `_notes`) make the file invalid. Gateways older than 0.12.0 require `db` in every entry: to stay valid for both, write the default sink path explicitly.
- **Recovery (`reply-recovery.json`, old name `xu-ly-bu.json`, `ZALO_XU_LY_BU_FILE`; missing file = off; edits hot-reload; keys have English names with the old ones still read — table in `features/reply_recovery.py`):** every `chu_ky_phut` the adapter takes, for each configured group, the messages (numeric ids) the policy decided to send to the model, or never decided at all (late recovered, still queued when the gateway stopped, dropped on a full queue — images included; the policy decides again on replay) that are older than `cho_toi_thieu_phut` and younger than `tuoi_toi_da_gio`, and classifies each against the profile's Hermes `state.db` (read-only). "Handled" is read from the plugin's own mark: every turn the adapter hands to Hermes carries the context line `- message_id: <id>` (`xu_ly_bu.dong_ma_tin`), which survives Hermes merging busy-time messages into one turn. If any turn containing the id completed it is `xong` (biased against replaying — Hermes also copies rows when it compacts a session); otherwise the newest decides: `xong` (final answer, including silent turns), `loi` (Hermes `failed_turn`), `dut` (no final answer and older than the wait), `dang_chay`, or `chua_toi` (no turn at all). `loi` / `dut` / `chua_toi` are replayed when `che_do` is `phat_lai`: the stored message goes back into that group's own inbound queue (same session, same policy, same send guards), with the original send time as the event timestamp and an extra context line `- xu_ly_bu: <send time in mui_gio, reason, attempt>` (set `mui_gio`, e.g. `"+07:00"`: the Hermes container usually runs in UTC, and that date is the date the assistant records); when the failed turn had already called a tool listed in `cong_cu_ghi`, the line says the data may already be written. Groups with queued messages or a running Hermes turn are skipped for that sweep. The attempt is counted durably *before* each replay; attempts are spaced by `gian_cach_phut` (the last interval repeats) and stop after `so_lan_toi_da` (default 10 with 15/30/60/120 min ≈ 17 h of outage inside the `tuoi_toi_da_gio` window; one WARNING per exhausted message). Messages that age out of `tuoi_toi_da_gio` are dropped silently (the report script still shows them with a larger `--gio`). `che_do: "do"` only logs `xử lý bù (CHỈ ĐO …)`. Messages logged before 0.12.0 have no meta row and are never replayed.
- **Platform:** `zalo_messages.platform` (an existing database gets the column when the store opens, old rows
  `zalo-user`). Every adapter of the gateway scans the same `reply-recovery.json`, so each one only takes candidates of its own
  platform — a twin group (same `chat_id` on Zalo and workchat) never replays a Zalo message into the app or the reverse.
- **Version-sensitive (Hermes 0.22.x):** `state.db` tables `sessions` / `messages` (`chat_id`, `role`, `content`, `platform_message_id`, `display_kind` = `failed_turn` / `steer`, `tool_calls`, `tool_name`), base-adapter `_active_sessions` / `_pending_messages`. Contract checks: `tests/test_xu_ly_bu.py`.
- **Not captured:** message recalls (the sidecar does not subscribe to undo events), so a message recalled during an outage can still be replayed. The sidecar recovers missed messages for at most `ZALO_USER_RECOVER_MAX_AGE_MS` (6 h) and `ZALO_USER_RECOVER_MAX_PAGES` (10 × 50) after reconnecting; anything beyond that is not in the log at all.

## Merge a bare image with the follow-up text (0.13.0)

People often send a photo first and the explanation a few seconds later; without this the assistant answers the photo alone (usually asking
what it is) and then answers again. With `image-text-merge.json` (or `CHAT_BRIDGE_IMAGE_TEXT_MERGE_FILE`; missing file = off, edits hot-reload,
invalid file = off + WARNING) a group listed under `groups` holds a **bare image** (photo message, no caption) per sender, before the per-chat
queue — capture and the chat log still run for each message the moment it arrives. Only images the pre-LLM policy would send to the model
with the image are held (`call_llm`, no `strip_media`); image files (`share.file`) are never held.

- Text or a captioned photo from the **same sender** within `wait_seconds` (default 30, each new bare image extends the wait, never beyond
  `max_hold_seconds` from the first, default 120; `max_images` default 10) → the held images and that message become **one turn**: the turn
  text lists every message in order with its send time (`utc_offset`), each earlier message carries its own `- message_id:` line, and the
  context block adds `- gop_tin: <n>`. Quote, reply target, reaction target and reply style come from the last message; mention flags are
  OR-ed; the policy sees `message_kind = image`, `has_media = true`. Every merged message gets its own decision mark in the chat log, so
  reply recovery sees all of them as handled.
- Timeout (or the image cap, or a voice / file / video / sticker / admin slash command from that sender): one held image goes on unchanged;
  two or more become one image-only turn. Other people's messages are never held and never touch someone else's batch.
- If the merged message would get a weaker decision than one of its parts (skip, silent, or stripped media), nothing is merged: each part is
  processed on its own as before (log `reason=weaker-decision`).
- Gateway stop: timers cancelled, held images dropped with one WARNING — they are already in the chat log without a decision mark, so reply
  recovery replays them (a merge group without reply recovery gets a WARNING at load). Log lines carry counts only:
  `image-text merge chat=<id> parts=<n> images=<k> reason=text|timeout|cap|other-kind` / `released=1 reason=…`.

## Shared Zalo skills (one copy for every profile)

Zalo-specific skills live in this repo under `skills/`, one mountable directory per kind, so a profile enables exactly what it needs by
listing directories in `skills.external_dirs` (a mount exposes the whole directory, hence the split):

| Directory | Skill | What it does |
|---|---|---|
| `skills/cam-xuc/` | `tha-cam-xuc-zalo-skill` | Teaches the `<react:…>` token (no script — the action lives in the plugin) |
| `skills/doc/` | `danh-sach-nhom-zalo-skill` | Groups the account is in, members and roles (owner / deputy), Excel export — reads the monitoring ledger only |
| `skills/ghi/` | `don-nhom-zalo-skill` | Member clean-up with a confirmation code; the only delete path goes through `scripts/xoa_thanh_vien_mot_lan.js` |
| `skills/anh-nhom/` | `doi-avatar-nhom-skill` | Change a group's avatar on an authorised member's in-group command (photo attached / quoted / sent just before, or the library's standard image); authority, target and image come from the chat log, never from the model; one ticket `{op: change_group_avatar}` into the gateway send outbox |

`scripts/thanh_vien_nhom.js` (read-only member list of given groups, one login without listener) is a plugin script for deterministic
callers. `tools/gui-zalo/gui_zalo.py` is the one path for an assistant's *proactive* message (Kanban task, cron, terminal): it sends only to
chats routed to the running profile, via `hermes send` at the root home (no second listener), and refuses profiles listed in a root-owned
`chinh-sach.yaml` (template `chinh-sach.yaml.mau`). Install it to a root-owned directory (for example `/opt/data/tools/gui-zalo/`). The skills depend on no external system: in a clean-up ticket protected people are KEPT and everyone else is
UNDECIDED until the requester decides. Site-specific values live in templates (`don-nhom.json.mau`) or environment variables, never in code. The
write skill's `don-nhom.json` must sit in a root-owned, read-only install directory (the script refuses an untrusted `DON_NHOM_CFG`), so
install `skills/` to such a directory rather than mounting the uid-writable plugin directory.

