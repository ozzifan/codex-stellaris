# Security Policy

## Local-Server Threat Model

**codex; Stellaris** runs a local FastAPI web server on `127.0.0.1:8765` by default. Because it reads and writes Paradox Launcher files (`dlc_load.json`, `launcher-v2.sqlite`) and deploys patch mods to your local `mod/` directory, it includes:

- **Host allowlist (`TrustedHostMiddleware`):** restricts accepted `Host` headers to `127.0.0.1`, `localhost`, and `[::1]` by default to prevent DNS rebinding attacks.
- **CSRF guard:** mutating `/api/*` requests require same-origin headers, reject `Sec-Fetch-Site: cross-site`, and require `X-Codex-Request: 1`.
- **Do not expose `--host 0.0.0.0` on untrusted networks:** binding to a non-loopback interface exposes unauthenticated write endpoints to anyone who can reach that port.

## Reporting a Vulnerability

Please open a private security advisory on GitHub (`https://github.com/ozzifan/codex-stellaris/security/advisories/new`) or contact **ozzifan** via GitHub rather than posting exploit details in a public issue before a fix is available.
