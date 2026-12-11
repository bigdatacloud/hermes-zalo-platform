# Optional Zalo OA MCP notes

`Duonghn257/zalo_mcp` addresses Zalo Official Account OpenAPI. It is intentionally not merged into the personal-account listener because:

1. OA and personal-account credentials have different security lifecycles.
2. OA group IDs/API behavior differ from personal-account `zca-js` groups.
3. Loading an unconfigured MCP server would slow or degrade every Hermes profile.
4. The inspected upstream repository has no license file, so its code is not copied.

A future OA module should be activated only after these prerequisites exist:

- Zalo OA App ID and secret stored outside `config.yaml`.
- OAuth callback URL and initial administrator grant.
- Mode-0600 rotating token store.
- Explicit allowed OA IDs/group IDs and upload roots.
- `dry_run=true` by default for send/create/update tools.
- Separate Hermes MCP entry with only the profiles that need OA access.

Until then, the installed Zalo Bot Platform adapter handles current Bot API probes, and this plugin handles the personal account.
