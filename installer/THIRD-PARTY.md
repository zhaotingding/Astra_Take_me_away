# Astra Take Me Away third-party components

- The Windows installer bundles the Rust window collector (`AstraCaptureRust.exe`) and a C# fallback. See `Rust.txt` in this directory for Rust standard library licenses and notices for the compiled dependencies, including windows, serde_json and regex.
- Builds with the optional Rust login supervisor (`AstraLauncher.exe`) include its standard library and dependency notices in `RustLauncher.txt`.
- Optional `AstraToken.dll` uses the o200k_base vocabulary and segmentation rules from tiktoken 0.14 (MIT). The tiktoken notice and `RustToken.txt` cover the vocabulary implementation and Rust dependencies.

- Astra Take Me Away by [zhaotingding](https://github.com/zhaotingding/Astra_Take_me_away) builds on [Codex TokenY1 v0.20.0 by yydmw7](https://github.com/yydmw7/codex-tokeny1-meter/tree/v0.20.0/plugins/codex-usage-meter). The application LICENSE contains the upstream MIT notice and the notice for these modifications.
- Dubias lmfpd scoring code and detector ship with the upstream MIT notice in dubias/runtime. The adapter uses QuickJS-NG (MIT) and a native build of the upstream ranking module using WABT wasm2c (Apache-2.0, Copyright 2018 WebAssembly Community Group participants). See tools/prepare_dubias.py and dubias/bridge.c for the changes.
- PyNaCl (Apache-2.0) with libsodium (ISC) verifies update manifests. License texts are included in this directory.
- ModelBank uses a private pipe to an isolated instance of the user's Edge or Chrome. Browsers and ModelBank resources are not bundled.
- Qt, Qt for Python (PySide6) and Shiboken 6.12.1 are dynamically linked and distributed with LGPLv3 and GPLv3 texts here. The DLLs in _internal can be replaced with compatible builds. See [Qt source archives](https://download.qt.io/archive/qt/) and [Qt for Python sources](https://code.qt.io/cgit/pyside/pyside-setup.git/).
- Python and third-party Python library notices are included here. The o200k_base vocabulary is used for local estimates via tiktoken.
- The application is packaged with PyInstaller and NSIS. The installer and application do not include the publisher's private signing key.
- Compressed Codex logs are read with backports.zstd and Zstandard. See the bundled LICENSE.txt and LICENSE_zstd.txt notices for backports.zstd.

## Offline sky atlas

- Stellar positions, visual magnitudes and B−V colour indices from [HYG v4.1](https://github.com/astronexus/HYG-Database/tree/main/hyg/CURRENT) by David Nash / Astronomy Nexus, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The atlas omits the Sun, selects stars through magnitude 7.5, converts right ascension to degrees and rounds coordinates and colour indices.
- Constellation figures from [ConstellationLines](https://github.com/MarcvdSluys/ConstellationLines), copyright 2005–2026 Marc van der Sluys, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). HR paths are converted to undirected edges and duplicate strokes removed. Seven close pairs use the corresponding HYG system as checked against the [Yale Bright Star Catalogue, fifth edition](https://github.com/brettonw/YaleBrightStarCatalog).
- The resulting data file `sky_catalog.json.gz` and its optional binary representation `sky_catalog.bin` are distributed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The binary table converts the same positions to double-precision unit vectors and marks the indexed constellation endpoints. The separate program code retains its own license.

## GitHub Octicons

[mark-github-16](https://github.com/primer/octicons/blob/main/icons/mark-github-16.svg) is bundled as light and dark PNGs in the AntTrail introduction.

MIT License

Copyright (c) 2026 GitHub Inc.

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
