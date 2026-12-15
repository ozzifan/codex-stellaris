# Security Policy

## Local-Server Threat Model

**Codex: Stellaris** runs a local FastAPI web server on `127.0.0.1:8765` by default. Because it reads and writes Paradox Launcher files (`dlc_load.json`, `launcher-v2.sqlite`) and deploys patch mods to your local `mod/` directory, it includes:

- **Host allowlist:** restricts accepted `Host` headers to `127.0.0.1`, `localhost`, and `[::1]` by default to prevent DNS-rebinding attacks. When bound to `0.0.0.0` or `::`, DNS-rebinding protection remains active for loopback, the machine's hostname, and local network interface IPs; pass `--allow-host <hostname>` to authorize additional custom hostnames (avoid `--allow-host '*'`, which disables `Host` checking).
- **CSRF guard:** mutating `/api/*` requests verify same-origin headers, reject `Sec-Fetch-Site: cross-site`, and require `X-Codex-Request: 1`.
- **Do not expose `--host 0.0.0.0` on untrusted networks:** binding to a non-loopback interface exposes unauthenticated write endpoints to anyone who can reach that port on your network.

## Reporting a Vulnerability

Please open a private security advisory on GitHub (`https://github.com/ozzifan/codex-stellaris/security/advisories/new`) or contact **ozzifan** via GitHub rather than posting exploit details in a public issue before a fix is available.
