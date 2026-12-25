# Astra Take Me Away third-party components

- Astra Take Me Away by [zhaotingding](https://github.com/zhaotingding/Astra_Take_me_away) builds on [Codex TokenY1 v0.20.0 by yydmw7](https://github.com/yydmw7/codex-tokeny1-meter/tree/v0.20.0/plugins/codex-usage-meter). The application LICENSE contains the upstream MIT notice and the notice for these modifications.
- Dubias lmfpd and Node.js 24.11.1 ship with their licenses in dubias. The lmfpd integration changes how the Codex CLI loads instructions and how a rejected numeric challenge is replaced. See dubias/lmfpd-codex.patch in the project source.
- Playwright Core 1.66.1 (Apache-2.0) automates the public ModelBank manual check in an isolated browser session. LICENSE, NOTICE and ThirdPartyNotices.txt ship in dubias/node_modules/playwright-core. Edge, Chrome and the ModelBank scoring resources are not bundled.
- Qt, Qt for Python (PySide6) and Shiboken 6.12.1 are dynamically linked and distributed with LGPLv3 and GPLv3 texts here. The DLLs in _internal can be replaced with compatible builds. See [Qt source archives](https://download.qt.io/archive/qt/) and [Qt for Python sources](https://code.qt.io/cgit/pyside/pyside-setup.git/).
- Python and third-party Python library notices are included here. The o200k_base vocabulary is used for local estimates via tiktoken.
- The application is packaged with PyInstaller and NSIS. The installer and application do not include the publisher's private signing key.
