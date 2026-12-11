# Third-party notices

## cuongdev/hermes-zalo-plugin

Selected implementation ideas and portions of the image metadata reader and Markdown-to-Zalo conversion were adapted from:

- Repository: https://github.com/cuongdev/hermes-zalo-plugin
- Inspected commit: `421398d3f2faa9b45533b6fd69db350e66e35d65`
- Copyright: © 2026 Cường Tuấn Nguyễn
- License: MIT

The full MIT license text is preserved in `licenses/hermes-zalo-plugin-MIT.txt`.

## OpenClaw zalouser

Inbound normalization and session-state behavior in `sidecar/sidecar.js` and `transports/zalo/adapter.py` were ported from the `zalouser`
extension of OpenClaw, around upstream version `2026.8.1`. See source comments for the exact adaptation points.

- Repository: https://github.com/openclaw/openclaw
- Copyright: © 2026 OpenClaw Foundation
- License: MIT, full text in `licenses/openclaw-MIT.txt`

## npm dependencies

Installed by `npm ci`, not redistributed in this repository. `scripts/patch-zca-bigint.js` modifies the installed copy of `zca-js`.

| Package | Version | License |
|---|---|---|
| [zca-js](https://github.com/RFS-ADRENO/zca-js) | 2.1.2 | MIT |
| [json-bigint](https://github.com/sidorares/json-bigint) | 1.0.0 | MIT |

Their transitive dependencies (`package-lock.json`) are under MIT, ISC, BSD-3-Clause, MIT AND Zlib, or WTFPL OR MIT. If you distribute a
build that contains `node_modules`, ship their license files with it.

## Duonghn257/zalo_mcp

Repository inspected at commit `1f10d7c3588f2db23cb9d029c91640e8bf17f338`. No source code was copied because the inspected repository did not contain a license file. Its high-level safety ideas—dry-run, path allowlisting, structured errors, token isolation and redacted stderr logging—were used only as design references.
