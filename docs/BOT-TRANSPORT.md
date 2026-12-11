# Official Bot transport (0.6.0)

## One package, separate identities

Install this repository as plugin `zalo-user-platform`. Keep existing personal
routes on `zalo-user`; configure Bot routes on `zalo`. Platform IDs are part of
the Hermes session namespace. Even if two chats have similar IDs or the same
profile, do not merge platform IDs or reuse credentials.

Bot mode is opt-in with `ZALO_BOT_ENABLED=true` in the gateway process environment.
Store only `ZALO_BOT_TOKEN` in the gateway's credential store / secret `.env`.
Non-secret process settings belong in the deployment configuration, not secret
files. A Bot token is neither a personal cookie nor an OA access token.

- One gateway/poller per token; local scoped token lock fails closed.
- Bot groups require an exact `gateway.profile_routes` entry with platform
  `zalo`. Existing Bot group IDs use `zgr-...`, not personal numeric group IDs.
- DMs additionally require the exact Bot chat ID in
  `ZALO_BOT_ALLOWED_DIRECT_CHATS` (comma-separated process setting).
- Configure profile tools under `platform_toolsets.zalo` as appropriate. A
  personal profile's `platform_toolsets.zalo-user` is not a Bot toolset.
- The adapter does not implement its own profile router: Hermes owns routing.

## Migrating an older standalone Bot plugin

1. Back up that plugin, gateway configuration and credentials without putting
   secrets or message history in Git.
2. Compare production customizations to this repo and your deployment;
   review differences rather than overwrite blindly.
3. Stop the old Bot listener and disable its plugin (`zalo-platform` in the
   older setup) before enabling this package's Bot mode. Preserve routes
   on `zalo`, credentials and history; do not reset sessions unnecessarily.
4. Polling and webhooks are mutually exclusive. Remove an existing webhook only
   as an explicitly approved migration action; this package does not silently
   take it over. Do not run an extra polling probe against a live token.
5. Start the gateway, verify one listener and identity, then test in an approved
   Bot DM/test group: inbound text, correct profile, response from the Bot,
   photo URL, typing, and safe refusal for a local document.
6. Confirm the actual response in the correct Bot conversation. API success or
   a generic `content_delivered` log is not proof of the correct identity.
7. Recheck personal traffic and receipts independently. Do not enable a second
   personal listener or change personal credentials for this migration.

## Capability boundaries

| Feature | Bot adapter contract |
|---|---|
| Identity | `getMe`, preserve `id` as string |
| Receive | `getUpdates` long polling, bounded backoff, message-ID dedupe |
| Incoming envelope | Observed flat and documented nested `result` event |
| Send text | `sendMessage`, plain text, chunk to API length limit |
| Send photo | `sendPhoto`, public HTTPS URL only; no local-path substitution |
| Typing | `sendChatAction` with `action: typing` |
| Local files/audio/video | Explicit unsupported error; no private path in chat |
| Quoted replies | No guaranteed native outbound reply targeting |
| Group ambient capture | Not available: provider determines which events arrive |
| Webhook server | Not implemented in this version |

No automatic retry for a send whose delivery is ambiguous. No automatic
personal-account fallback. Polling has no documented Telegram-style offset,
update ID or replay guarantee; bounded in-process dedupe is not durable
exactly-once delivery across restarts. Zalo recommends webhooks for production;
this first integration retains the existing polling architecture, not webhook
parity. Inbound rich media/quote data must not be advertised beyond tested
adapter behavior.

## Official API references

Audited 2026-09-05; this is documentation evidence, not authenticated API testing.

- Base: `https://bot-api.zaloplatforms.com/bot<TOKEN>/<method>`; POST JSON.
- [Authentication](https://bot.zapps.me/docs/authorize/)
- [getMe](https://bot.zapps.me/docs/apis/getMe/)
- [getUpdates](https://docs.zaloplatforms.com/docs/BOT/apis/getUpdates)
- [sendMessage](https://docs.zaloplatforms.com/docs/BOT/apis/sendMessage)
- [sendPhoto](https://bot.zapps.me/docs/apis/sendPhoto/)
- [sendChatAction](https://docs.zaloplatforms.com/docs/BOT/apis/sendChatAction)
- [Inbound events / webhook](https://docs.zaloplatforms.com/docs/BOT/webhook)
- [Group behavior](https://bot.zapps.me/docs/build-bot-interaction-with-group/)

No `sendDocument` endpoint is documented in the Bot reference. OA has a file
API but different authentication and envelopes: it is not a fallback.

## Validation and deployment status

Run the README test commands. Additionally, in an installed Hermes environment:

```bash
python scripts/smoke-hermes-registration.py
```

The smoke test uses real Hermes registration and adapter factories with a
temporary home; it neither connects nor reads production credentials. Unit
HTTP fixtures are synthetic test inputs, not claims about successful live sends.

