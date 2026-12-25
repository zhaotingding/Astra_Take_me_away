"""Build the macOS .app bundle + .dmg disk image and sign the macos-latest channel manifest."""
from __future__ import annotations

import argparse
import base64
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
from urllib.request import urlopen

from PIL import Image, ImageDraw
import publisher

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HUD = ROOT / 'hud'
sys.path.insert(0, str(HUD))
import release
from context_mix import VOCAB, local_encoder
from local_io import _macho_arch_score
from updates import canonical


def license_text(path: Path, url: str, sha256: str):
    if not path.exists():
        with urlopen(url, timeout=25) as response:
            data = response.read()
    else:
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f'License text changed, review before building: {url}')
    if not path.exists():
        path.write_bytes(data)


def build_icns(output: Path):
    size = 512
    im = Image.new('RGBA', (size, size))
    p = ImageDraw.Draw(im)
    p.rounded_rectangle((8, 8, 504, 504), 116, '#101d32')
    p.arc((64, 64, 448, 448), 130, 308, '#48dafa', 26)
    p.arc((64, 64, 448, 448), 320, 470, '#38e9a9', 26)
    p.polygon([(256, 102), (380, 364), (256, 304), (132, 364)], fill='#f0faff')
    p.polygon([(256, 188), (280, 274), (232, 274)], fill='#101d32')
    im.save(output, format='ICNS')


def build_capture_mac(work: Path, arch: str) -> Path:
    target_triple = 'arm64-apple-macos13.0' if arch == 'arm64' else 'x86_64-apple-macos13.0'
    output = work / 'AstraCaptureMac'
    subprocess.run(
        [
            'swiftc', '-O',
            '-target', target_triple,
            '-framework', 'AppKit',
            '-framework', 'ApplicationServices',
            str(HUD / 'macos_capture.swift'),
            '-o', str(output),
        ],
        check=True,
    )
    os.chmod(output, 0o755)
    return output


def bundle_display_name(test: bool) -> str:
    return 'Astra Take Me Away Test' if test else 'Astra Take Me Away'


def bundle_identifier(test: bool) -> str:
    return 'com.zhaotingding.astra-take-me-away-test' if test else 'com.zhaotingding.astra-take-me-away'


def patch_info_plist(app_bundle: Path, version: str, test: bool):
    plist_path = app_bundle / 'Contents' / 'Info.plist'
    info = plistlib.loads(plist_path.read_bytes()) if plist_path.is_file() else {}
    display = bundle_display_name(test)
    info.update({
        'CFBundleName': display,
        'CFBundleDisplayName': display,
        'CFBundleIdentifier': bundle_identifier(test),
        'CFBundleShortVersionString': version,
        'CFBundleVersion': version,
        'CFBundlePackageType': 'APPL',
        'CFBundleExecutable': 'AstraHUD',
        'CFBundleIconFile': 'astra.icns',
        'LSMinimumSystemVersion': '13.0',
        'NSHighResolutionCapable': True,
        'NSPrincipalClass': 'NSApplication',
        'NSAccessibilityUsageDescription': (
            'Astra Take Me Away 需要辅助功能权限来识别前台 Codex 对话标题与输入栏位置，'
            '以便自动跟随当前对话；不会记录或上传聊天内容。'
        ),
    })
    plist_path.write_bytes(plistlib.dumps(info, fmt=plistlib.FMT_XML))


def copy_third_party_licenses(work: Path, licenses_dir: Path):
    licenses_dir.mkdir(parents=True, exist_ok=True)
    for name, sha in [
        ('LGPL-3.0-only', 'da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768'),
        ('GPL-3.0-only', '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903'),
    ]:
        text = work / f'{name}.txt'
        license_text(text, f'https://raw.githubusercontent.com/qt/qtbase/dev/LICENSES/{text.name}', sha)
        shutil.copy2(text, licenses_dir)
    shutil.copy2(HERE / 'THIRD-PARTY.md', licenses_dir)
    for candidate in (Path(sys.prefix) / 'LICENSE_PYTHON.txt', Path(sys.prefix) / 'LICENSE.txt'):
        if candidate.is_file():
            shutil.copy2(candidate, licenses_dir / 'Python.txt')
            break
    for package in ('PySide6-Essentials', 'shiboken6', 'tiktoken', 'cryptography', 'packaging',
                    'regex', 'requests', 'certifi', 'urllib3', 'charset_normalizer', 'idna'):
        try:
            dist = metadata.distribution(package)
        except metadata.PackageNotFoundError:
            if package == 'PySide6-Essentials':
                dist = metadata.distribution('PySide6')
            else:
                raise
        for file in dist.files or []:
            if '.dist-info' in str(file) and 'license' in file.name.lower():
                shutil.copy2(dist.locate_file(file), licenses_dir / f'{package}-{file.name}')


def freeze_macos_app(work: Path, version: str, arch: str, test: bool, pub: str) -> Path:
    if work.exists():
        shutil.rmtree(work)
    src = work / 'src'
    src.mkdir(parents=True, exist_ok=True)
    for file in HUD.glob('*.py'):
        shutil.copy2(file, src)

    channel = (HUD / 'release.py').read_text(encoding='utf-8')
    if test:
        shutil.copy2(HERE / 'test_driver.py', src)
        for name, value in [('TEST', True), ('PUBLIC_KEY', pub), ('VERSION', version)]:
            channel, count = re.subn(rf'^{name} = .*$', f'{name} = {value!r}', channel, flags=re.M)
            if count != 1:
                raise ValueError(f'Missing or duplicate release assignment: {name}')
        channel += "\nBASE = 'http://127.0.0.1:49261/releases'\n"
    (src / 'release.py').write_text(channel, encoding='utf-8')

    capture_bin = build_capture_mac(work, arch)
    icns_path = work / 'astra.icns'
    build_icns(icns_path)

    subprocess.run(
        [
            sys.executable, '-m', 'PyInstaller',
            '--noconfirm', '--windowed', '--onedir',
            '--name', 'AstraHUD',
            '--icon', str(icns_path),
            '--osx-bundle-identifier', bundle_identifier(test),
            '--hidden-import', 'tiktoken_ext.openai_public',
            '--add-data', f'{icns_path}:.',
            '--log-level', 'WARN',
            '--exclude-module', 'tkinter',
            '--exclude-module', 'tk_hud',
            '--exclude-module', 'PySide6.QtWebEngineCore',
            str(src / 'desktop.py'),
        ],
        cwd=work,
        check=True,
    )

    raw_bundle = work / 'dist' / 'AstraHUD.app'
    final_bundle = work / 'dist' / f'{bundle_display_name(test)}.app'
    if final_bundle.exists():
        shutil.rmtree(final_bundle)
    raw_bundle.rename(final_bundle)

    contents = final_bundle / 'Contents'
    macos_dir = contents / 'MacOS'
    resources_dir = contents / 'Resources'
    frameworks_dir = contents / 'Frameworks'
    for bad in ('_tkinter.so', '_tk_data', '_tcl_data'):
        if (frameworks_dir / bad).exists() or (resources_dir / bad).exists():
            raise RuntimeError(f'Unexpected Tcl/Tk artifact in Qt bundle: {bad}')

    # TN2206 compliant layout: native binaries in Contents/MacOS, data assets in Contents/Resources.
    shutil.copy2(capture_bin, macos_dir / 'AstraCaptureMac')
    os.chmod(macos_dir / 'AstraCaptureMac', 0o755)

    dubias = ROOT / 'dubias'
    node_src = dubias / 'node'
    if not node_src.is_file():
        raise RuntimeError('Missing dubias/node. Run bash tools/prepare-dubias.sh before building.')
    target_machine = 'arm64' if arch == 'arm64' else 'x86_64'
    if _macho_arch_score(node_src, machine=target_machine) < 2:
        raise RuntimeError(f'dubias/node does not natively match target architecture {arch}')
    shutil.copy2(node_src, macos_dir / 'node')
    os.chmod(macos_dir / 'node', 0o755)

    bundle_dubias = resources_dir / 'dubias'
    shutil.copytree(dubias / 'node_modules', bundle_dubias / 'node_modules', symlinks=True)
    for name in ('modelbank.cjs', 'NODE-LICENSE.txt', 'LICENSE.lmfpd', 'package.json', 'package-lock.json'):
        shutil.copy2(dubias / name, bundle_dubias / name)

    vocab = ROOT / 'context-runtime' / 'encoding' / VOCAB
    (resources_dir / 'context-runtime' / 'encoding').mkdir(parents=True, exist_ok=True)
    shutil.copy2(vocab, resources_dir / 'context-runtime' / 'encoding' / VOCAB)
    shutil.copy2(HUD / 'LICENSE', resources_dir / 'LICENSE')
    shutil.copy2(ROOT / '使用说明.md', resources_dir / '使用说明.md')
    shutil.copy2(icns_path, resources_dir / 'astra.icns')
    copy_third_party_licenses(work, resources_dir / 'licenses')
    patch_info_plist(final_bundle, version, test)

    required = [
        macos_dir / 'AstraHUD',
        macos_dir / 'AstraCaptureMac',
        macos_dir / 'node',
        bundle_dubias / 'modelbank.cjs',
        bundle_dubias / 'node_modules' / 'lmfpd' / 'bin' / 'fpd.js',
        resources_dir / 'context-runtime' / 'encoding' / VOCAB,
        contents / 'Info.plist',
    ]
    for item in required:
        if not item.is_file() or not item.stat().st_size:
            raise RuntimeError(f'Missing required macOS bundle file: {item}')

    identity = os.environ.get('APPLE_CODESIGN_IDENTITY', '-').strip() or '-'
    extra_flags = ['--options', 'runtime', '--timestamp'] if identity != '-' else []
    for helper in (macos_dir / 'AstraCaptureMac', macos_dir / 'node'):
        subprocess.run(['codesign', '--force', '--sign', identity, *extra_flags, str(helper)], check=True)
    subprocess.run(['codesign', '--force', '--deep', '--sign', identity, *extra_flags, str(final_bundle)], check=True)
    subprocess.run(['codesign', '--verify', '--deep', '--strict', str(final_bundle)], check=True)
    return final_bundle


def package_dmg(work: Path, app_bundle: Path, output: Path, test: bool):
    stage = work / 'dmg-root'
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)
    subprocess.run(['ditto', str(app_bundle), str(stage / app_bundle.name)], check=True)
    (stage / 'Applications').symlink_to('/Applications')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    subprocess.run(
        [
            'hdiutil', 'create',
            '-volname', bundle_display_name(test),
            '-srcfolder', str(stage),
            '-ov',
            '-format', 'UDZO',
            str(output),
        ],
        check=True,
    )


def main():
    if sys.platform != 'darwin':
        raise RuntimeError('build_macos.py must be executed on macOS (PyInstaller & swiftc are native tools).')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--test-version', help='Isolated loopback test DMG & manifest')
    parser.add_argument('--arch', choices=('arm64', 'x64'), default=release.macos_arch())
    args = parser.parse_args()

    test = args.test_version is not None
    version = args.test_version if test else release.MACOS_VERSION
    if not re.fullmatch(r'(?:0|[1-9]\d{0,3})(?:\.(?:0|[1-9]\d{0,3})){2}', version):
        raise ValueError('Expected a stable three-part version number')
    if test:
        release.APP_ID += '-Test'

    subprocess.run(
        ['git', 'apply', '--reverse', '--check', '--directory=dubias/node_modules/lmfpd', 'dubias/lmfpd-codex.patch'],
        cwd=ROOT,
        check=True,
    )
    signer = publisher.key(test, create=test)
    public = publisher.public(signer)
    if not test and public != release.PUBLIC_KEY:
        raise ValueError('The local signing key does not match the pinned publisher key')

    license_text(
        ROOT / 'dubias' / 'NODE-LICENSE.txt',
        'https://raw.githubusercontent.com/nodejs/node/v24.11.1/LICENSE',
        '537308465103a306d0e3eecf42632b4ff1b48aaaec044e9fc10a78c81fd00b34',
    )
    if not local_encoder():
        raise RuntimeError('Prepare context vocabulary (python tools/prepare-context.py) before building')

    dist_base = Path(os.environ.get('ASTRA_TEST_DIST', HERE / 'dist' / 'test-macos')) if test else (HERE / 'dist' / 'stable-macos')
    target = dist_base.resolve() / f'{version}-{args.arch}'
    work = target / 'work'
    dmg_name = release.filename(version, platform_name='darwin', machine=args.arch)
    output = target / dmg_name
    manifest_file = target / release.manifest_name(platform_name='darwin', machine=args.arch)

    app_bundle = freeze_macos_app(work, version, args.arch, test, public)
    package_dmg(work, app_bundle, output, test)

    with output.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    item = dict(version=version, repo=release.REPOSITORY, file=output.name, size=output.stat().st_size, sha256=digest)
    signature = base64.b64encode(signer.sign(canonical(item))).decode('ascii')
    manifest_file.write_text(json.dumps(dict(release=item, signature=signature), indent=2), encoding='utf-8')
    print(output, digest)


if __name__ == '__main__':
    main()
