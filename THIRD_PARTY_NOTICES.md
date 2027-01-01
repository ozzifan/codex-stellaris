# Third-Party Notices

**Codex: Stellaris** incorporates or depends on the following open-source packages.

## Bundled Frontend Packages (`stellaris_codex/static/`)

| Package | License | Repository |
|---|---|---|
| `react` | MIT | https://github.com/facebook/react |
| `react-dom` | MIT | https://github.com/facebook/react |
| `lucide-react` | ISC | https://github.com/lucide-icons/lucide |

## Python Runtime Dependencies

| Package | License | Repository |
|---|---|---|
| `fastapi` | MIT | https://github.com/fastapi/fastapi |
| `starlette` | BSD-3-Clause | https://github.com/encode/starlette |
| `uvicorn` | BSD-3-Clause | https://github.com/encode/uvicorn |
| `httpx` | BSD-3-Clause | https://github.com/encode/httpx |
| `psutil` | BSD-3-Clause | https://github.com/giampaolo/psutil |
| `packaging` | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging |

## Windows Installer Bundle

The Windows installer (`Codex-Stellaris-<version>-Setup.exe`) bundles the following additional components and transitive runtime Python dependencies (computed from installed `importlib.metadata` for `fastapi`, `uvicorn`, `httpx`, `psutil`, and `packaging`, excluding optional extras):

| Component | License | Source / Notes |
|---|---|---|
| Python runtime (and its bundled libraries) | PSF-2.0 | https://www.python.org/ |
| MinGit `2.56.1.2` (Git for Windows) | GPLv2 | https://github.com/git-for-windows/git |
| `pystray` | LGPLv3 | Optional `[windows]` extra, bundled only in the Windows installer (https://github.com/moses-palmer/pystray) |
| `Pillow` | HPND | Optional `[windows]` extra, bundled only in the Windows installer (https://github.com/python-pillow/Pillow) |
| PyInstaller bootloader | GPLv2 with the PyInstaller bootloader exception | Used to build the Windows executables (https://github.com/pyinstaller/pyinstaller) |

### Bundled Runtime Python Dependency Closure

| Package | License (from metadata) | Repository |
|---|---|---|
| `annotated-doc` | MIT | https://github.com/fastapi/annotated-doc |
| `annotated-types` | MIT | https://github.com/annotated-types/annotated-types |
| `anyio` | MIT | https://github.com/agronholm/anyio |
| `certifi` | MPL-2.0 | https://github.com/certifi/python-certifi |
| `click` | BSD-3-Clause | https://github.com/pallets/click/ |
| `colorama` | License :: OSI Approved :: BSD License | https://github.com/tartley/colorama |
| `fastapi` | MIT | https://github.com/fastapi/fastapi |
| `h11` | MIT | https://github.com/python-hyper/h11 |
| `httpcore` | BSD-3-Clause | https://www.encode.io/httpcore/ |
| `httpx` | BSD-3-Clause | https://github.com/encode/httpx |
| `idna` | BSD-3-Clause | https://github.com/kjd/idna |
| `opentelemetry-api` | Apache-2.0 | https://github.com/open-telemetry/opentelemetry-python/tree/main/opentelemetry-api |
| `packaging` | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging |
| `psutil` | BSD-3-Clause | https://github.com/giampaolo/psutil |
| `pydantic` | MIT | https://github.com/pydantic/pydantic |
| `pydantic_core` | MIT | https://github.com/sponsors/samuelcolvin |
| `starlette` | BSD-3-Clause | https://github.com/Kludex/starlette |
| `typing_extensions` | PSF-2.0 | https://github.com/python/typing_extensions |
| `typing-inspection` | MIT | https://github.com/pydantic/typing-inspection |
| `uvicorn` | BSD-3-Clause | https://github.com/sponsors/Kludex |

## Repository Automation Scripts (`scripts/`)

| File | Source | License |
|---|---|---|
| `scripts/gh.sh`, `scripts/edit-issue-labels.sh` | [anthropics/claude-code-action](https://github.com/anthropics/claude-code-action) (`scripts/`, commit `5b27949`) | MIT, Copyright (c) 2025 Anthropic, PBC |

These run only inside the repository's GitHub Actions workflows; they are not part of the app.

## Adapted Source Code (`stellaris_codex/validate/`)

| File | Source | License |
|---|---|---|
| `stellaris_codex/validate/script_docs.py`, `stellaris_codex/validate/script_check.py` | [Dukko/DrukhalManager](https://github.com/Dukko/DrukhalManager) (`core/src/paradox/script_docs.rs`, `core/src/merge/script_check.rs`, commit `f0957f0`) | MIT |

```text
MIT License

Copyright (c) 2020 Mario (bcssov), author of Irony Mod Manager
Copyright (c) 2026 Dukko

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
