"""Build the per-user NSIS installer and sign the matching update manifest."""
import argparse
import base64
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen

from packaging.version import Version
from PIL import Image, ImageDraw
import publisher

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HUD = ROOT/'hud'
THEME_ASSETS = ('steam-steel.jpg', 'steam-plates.jpg', 'steam-nameplate.jpg',
                'steam-chips.png', 'steam-grain.png', 'steam-rust.png', 'sky_catalog.json.gz')
sys.path.insert(0, str(HUD))
import release
from updates import canonical
from context_mix import local_encoder, VOCAB


def license_text(path, url, sha256):
    if not path.exists():
        with urlopen(url, timeout=25) as response:
            data = response.read()
    else:
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f'License text changed, review before building: {url}')
    if not path.exists():
        path.write_bytes(data)


def icon(file):
    im = Image.new('RGBA', (256, 256))
    p = ImageDraw.Draw(im)
    p.rounded_rectangle((4, 4, 252, 252), 60, '#101d32')
    p.arc((32, 32, 224, 224), 130, 308, '#48dafa', 13)
    p.arc((32, 32, 224, 224), 320, 470, '#38e9a9', 13)
    p.polygon([(128, 51), (190, 182), (128, 152), (66, 182)], fill='#f0faff')
    p.polygon([(128, 94), (140, 137), (116, 137)], fill='#101d32')
    im.save(file, sizes=[(n,n) for n in (16,24,32,48,64,128,256)])


def build_capture(work):
    # 只在构建机编译，用户端不运行脚本或编译器。使用 Windows 自带的 UI Automation。
    framework = Path(os.environ['SystemRoot'])/'Microsoft.NET'/'Framework64'/'v4.0.30319'
    output = work/'AstraCapture.exe'
    assemblies = ['System', 'System.Core', 'System.Drawing', 'System.Windows.Forms', 'System.Web.Extensions',
                  'WPF/WindowsBase', 'WPF/UIAutomationTypes', 'WPF/UIAutomationClient']
    subprocess.run([str(framework/'csc.exe'), '/nologo', '/noconfig', '/optimize+', '/target:exe',
                    '/platform:x64', '/codepage:65001', '/out:'+str(output),
                    *['/reference:'+str(framework/(name+'.dll')) for name in assemblies],
                    str(HUD/'AstraCapture.cs')], check=True)
    return output


def build_native(work, manifest, binary_name, notice, env=None, *, library=False):
    """Resolve the executable and notices from the same locked Rust build."""
    args = ['--locked', '--manifest-path', str(manifest)]
    target = os.environ.get('CARGO_TARGET_DIR') or str(work/'cargo-target')
    component = ['--lib'] if library else ['--bin', binary_name]
    log = subprocess.check_output(['cargo', 'build', '--release', *args, *component,
                                   '--target-dir', target, '--message-format=json-render-diagnostics'],
                                  text=True, encoding='utf8', env=env)
    artifacts = [row for row in map(json.loads, log.splitlines()) if row['reason'] == 'compiler-artifact']
    binary, = [Path(path) for row in artifacts if row['target']['name'] == binary_name
               for path in row['filenames'] if path.endswith('.dll' if library else '.exe')]
    used = {row['package_id'] for row in artifacts}
    packages = json.loads(subprocess.check_output(['cargo', 'metadata', '--format-version', '1', *args]))
    notices = []
    for package in packages['packages']:
        if package['id'] not in used or not package['source']:
            continue
        folder = Path(package['manifest_path']).parent
        files = sorted(path for path in folder.iterdir() if path.is_file() and
                       path.name.lower().startswith(('license', 'copying', 'notice')))
        if not files:
            raise RuntimeError('Missing Rust dependency license: '+package['name'])
        notices.append(f"{package['name']} {package['version']} ({package['license']})")
        notices.extend(file.read_text(encoding='utf8') for file in files)
    sysroot = Path(subprocess.check_output(['rustc', '--print', 'sysroot'], encoding='utf8').strip())
    for name in ('MIT', 'Apache-2.0'):
        notices.append((sysroot/'share/doc/rust/licenses'/(name+'.txt')).read_text(encoding='utf8'))
    (work/notice).write_text('\n\n'.join(notices), encoding='utf8')
    return binary


def build_rust_capture(work):
    return build_native(work, ROOT/'native/Cargo.toml', 'astra-capture', 'Rust.txt')


def bundle_launcher(work, app):
    from PyInstaller.utils.win32 import icon as win_icon, versioninfo
    binary = build_native(work, ROOT/'native/astra-launcher/Cargo.toml', 'astra-launcher',
                          'RustLauncher.txt', dict(os.environ, ASTRA_LAUNCHER_APP_ID=release.APP_ID))
    launcher = app/'AstraLauncher.exe'
    shutil.copyfile(binary, launcher)
    win_icon.CopyIcons_FromIco(str(launcher), [str(work/'astra.ico')])
    path = work/'launcher-version.txt'
    path.write_text((work/'version.txt').read_text().replace('AstraHUD.exe', launcher.name))
    info = versioninfo.load_version_info_from_text_file(str(path))
    versioninfo.write_version_info_to_executable(str(launcher), info)
    shutil.copy2(work/'RustLauncher.txt', app/'licenses')
    if not launcher.stat().st_size or not (app/'licenses/RustLauncher.txt').stat().st_size:
        raise RuntimeError('Missing Rust launcher or license')


def windows_version(version):
    parsed = Version(version)
    return (*parsed.release, parsed.pre[1] if parsed.pre else 0)


def bundle_sky(work, app):
    from sky_atlas import catalog
    from sky_projection import read_table, write_table

    binary = build_native(work, ROOT/'native/astra-sky/Cargo.toml', 'astra_sky',
                          'RustSky.txt', library=True)
    source = app/'_internal/sky_catalog.json.gz'
    table = source.with_name('sky_catalog.bin')
    stars, lines = catalog()
    write_table(source, table, stars, lines)
    packed, edges = read_table(source, table)
    if list(packed) != stars or edges != lines:
        raise ValueError('Sky atlas round trip failed')
    shutil.copy2(binary, app/'_internal/AstraSky.dll')
    shutil.copy2(work/'RustSky.txt', app/'licenses')


def freeze(work, version, test, pub, *, rust_capture=True, rust_launcher=False, rust_token=False,
           rust_sky=False):
    src = work/'src'
    src.mkdir(parents=True, exist_ok=True)
    for file in HUD.glob('*.py'):
        shutil.copy2(file, src)
    for name in THEME_ASSETS:
        shutil.copy2(HUD/name,src/name)
    channel = (HUD/'release.py').read_text(encoding='utf-8')
    if rust_capture:
        channel = channel.replace('RUST_CAPTURE = False', 'RUST_CAPTURE = True')
        if 'RUST_CAPTURE = True' not in channel.splitlines():
            raise RuntimeError('Failed to enable the bundled Rust collector')
    if not test and release.BETA_VERSION.fullmatch(version):
        channel = channel.replace(f"VERSION = '{release.VERSION}'", f"VERSION = '{version}'")
    if test:
        shutil.copy2(HERE/'test_driver.py', src)
        for name, value in [('TEST', True), ('PUBLIC_KEY', pub), ('VERSION', version)]:
            channel, count = re.subn(rf'^{name} = .*$', f'{name} = {value!r}', channel, flags=re.M)
            if count != 1:
                raise ValueError(f'Missing or duplicate release assignment: {name}')
        channel += "\nBASE = 'http://127.0.0.1:49261/releases'\nRELEASES_API = BASE\nCHANNEL_BASE = BASE + '/channel'\n"
    # 只读绘图缓存随绘制代码及原始材质失效，同版本本机迭代也能识别。
    art = hashlib.sha256()
    textures = (name for name in THEME_ASSETS if name.startswith('steam-'))
    for name in ('skin_industrial.py', 'skin_scene.py', 'steam_material.py', *textures):
        art.update((src/name).read_bytes())
    channel += f"\nSTEAM_ART = {art.hexdigest()!r}\n"
    (src/'release.py').write_text(channel, encoding='utf-8')
    capture = build_capture(work)
    native = build_rust_capture(work) if rust_capture else None
    icon(work/'astra.ico')
    nums = windows_version(version)
    info = dict(FileDescription='Astra Take Me Away', ProductName='Astra Take Me Away',
                OriginalFilename='AstraHUD.exe', FileVersion=version, ProductVersion=version)
    strings = ','.join(f'StringStruct({k!r},{v!r})' for k,v in info.items())
    (work/'version.txt').write_text(f"""VSVersionInfo(ffi=FixedFileInfo(filevers={nums},prodvers={nums},
 mask=63,flags=0,OS=262148,fileType=1,subtype=0,date=(0,0)),
 kids=[StringFileInfo([StringTable('040904B0',[{strings}])]),
 VarFileInfo([VarStruct('Translation',[1033,1200])])])""")
    # 直接调用环境中的 python.exe 时，PATH 仍可能优先指向 base 的旧版 OpenSSL。
    dll_dir = Path(sys.prefix)/'Library'/'bin'
    build_env = os.environ.copy()
    build_env['PATH'] = str(dll_dir) + os.pathsep + build_env.get('PATH', '')
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--windowed', '--onedir',
                    '--name', 'AstraHUD', '--icon', 'astra.ico', '--version-file', 'version.txt',
                    '--hidden-import', '_cffi_backend', '--exclude-module', 'cryptography',
                    '--exclude-module', 'setuptools', '--exclude-module', 'distutils',
                    '--exclude-module', 'PySide6.QtNetwork',
                    '--hidden-import', 'tiktoken_ext.openai_public', '--add-data', 'astra.ico:.',
                    '--log-level', 'WARN',
                    '--exclude-module', 'tkinter', '--exclude-module', 'tk_hud',
                    '--exclude-module', 'PySide6.QtWebEngineCore', str(src/'desktop.py')],
                   cwd=work, env=build_env, check=True)
    app = work/'dist'/'AstraHUD'
    # 在生成安装清单前核对实际收集的 DLL，避免开发机 PATH 掩盖缺件或混装。
    for name in ('libcrypto-3-x64.dll', 'libssl-3-x64.dll'):
        if asset(app/'_internal'/name) != asset(dll_dir/name):
            raise RuntimeError(f'Bundled {name} does not match {dll_dir}')
    subprocess.run([str(app/'AstraHUD.exe'), '--check-https'], cwd=app, check=True, timeout=30,
                   env=dict(os.environ, PATH=str(Path(os.environ['SystemRoot'])/'System32')))
    if any((app/'_internal'/name).exists() for name in ('_tkinter.pyd', '_tk_data', '_tcl_data')):
        raise RuntimeError('Unexpected Tcl/Tk dependencies in the Qt distribution')
    for name in THEME_ASSETS:
        shutil.copy2(src/name,app/'_internal'/name)
    import steam_material
    from skin_industrial import render_bubbles
    steam_material.build(app/'_internal')
    steam_material.build_bubbles(app/'_internal', render_bubbles)
    shutil.copy2(capture, app/'_internal'/capture.name)
    # 只打包自测通过的计分资源，开发目录可能同时保留旧版对照环境。
    runtime = Path('dubias/runtime')
    (app/runtime).mkdir(parents=True)
    for name in ('core.js','rerank.dll','shared_detector.bin','models.json','LICENSE.lmfpd'):
        shutil.copy2(ROOT/runtime/name, app/runtime)
    qt = app/'_internal/PySide6'
    plugins = {'platforms/qwindows.dll', 'styles/qmodernwindowsstyle.dll', 'iconengines/qsvgicon.dll',
               'imageformats/qico.dll', 'imageformats/qsvg.dll', 'imageformats/qgif.dll', 'imageformats/qjpeg.dll'}
    for file in (qt/'plugins').rglob('*.dll'):
        if file.relative_to(qt/'plugins').as_posix() not in plugins:
            file.unlink()
    # NSIS 会保留空目录，但升级清单只记录文件。构建时移除裁剪留下的空插件目录。
    for folder in (qt/'plugins').iterdir():
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    for file in (qt/'translations').glob('*.qm'):
        if not re.search(r'_(zh|en)(_|$)', file.stem):
            file.unlink()
    if not (qt/'opengl32sw.dll').is_file() or not list((app/'_internal').glob('_cffi_backend*.pyd')):
        raise RuntimeError('Missing software renderer or signature backend')
    if not test and ((src/'test_driver.py').exists() or (qt/'QtTest.pyd').exists() or (qt/'Qt6Test.dll').exists()):
        raise RuntimeError('Unexpected test driver in production build')
    vocab = ROOT/'context-runtime'/'encoding'/VOCAB
    (app/'context-runtime'/'encoding').mkdir(parents=True)
    shutil.copy2(vocab, app/'context-runtime'/'encoding')
    shutil.copy2(HUD/'LICENSE', app/'LICENSE')
    shutil.copy2(ROOT/'使用说明.md', app)
    licenses = app/'licenses'
    licenses.mkdir()
    if rust_launcher:
        bundle_launcher(work, app)
    if rust_sky:
        bundle_sky(work, app)
    if rust_token:
        token = build_native(work, ROOT/'native/astra-token/Cargo.toml', 'astra_token',
                             'RustToken.txt', dict(os.environ, ASTRA_BUILD_PYTHON=sys.executable), library=True)
        shutil.copy2(token, app/'_internal/AstraToken.dll')
        shutil.copy2(work/'RustToken.txt', licenses)
    if native:
        shutil.copy2(native, app/'_internal/AstraCaptureRust.exe')
        shutil.copy2(work/'Rust.txt', licenses)
    if rust_capture:
        for name in ('_internal/AstraCaptureRust.exe', '_internal/AstraCapture.exe', 'licenses/Rust.txt'):
            if not (app/name).is_file() or not (app/name).stat().st_size:
                raise RuntimeError('Missing capture component: '+name)
    for name, sha in [('LGPL-3.0-only', 'da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768'),
                      ('GPL-3.0-only', '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903')]:
        text = work/(name+'.txt')
        license_text(text, 'https://raw.githubusercontent.com/qt/qtbase/dev/LICENSES/'+text.name, sha)
        shutil.copy2(text, licenses)
    shutil.copy2(HERE/'THIRD-PARTY.md', licenses)
    shutil.copy2(Path(sys.prefix)/'LICENSE_PYTHON.txt', licenses/'Python.txt')
    for package in ('PySide6-Essentials', 'shiboken6', 'backports.zstd', 'tiktoken', 'pynacl', 'quickjs-ng', 'cffi', 'packaging',
                    'regex', 'requests', 'certifi', 'urllib3', 'charset_normalizer', 'idna'):
        dist = metadata.distribution(package)
        for file in dist.files or []:
            if '.dist-info' in str(file) and 'license' in file.name.lower():
                shutil.copy2(dist.locate_file(file), licenses/(package+'-'+file.name))
    shutil.copy2(licenses/'packaging-LICENSE.APACHE', licenses/'wasm2c-LICENSE.APACHE')
    return app


def build_transaction(work, app, test, version):
    # One version-specific inventory for staging, rollback, retirement and uninstall.
    # Keep it inside the helper so extraction cannot silently replace the reference.
    required = ['AstraHUD.exe', '_internal/AstraCapture.exe', '_internal/base_library.zip',
                f'_internal/python{sys.version_info.major}{sys.version_info.minor}.dll',
                '_internal/PySide6/Qt6Core.dll', '_internal/PySide6/Qt6Widgets.dll',
                '_internal/PySide6/plugins/platforms/qwindows.dll', 'dubias/runtime/core.js',
                'dubias/runtime/rerank.dll', 'dubias/runtime/models.json',
                'dubias/runtime/shared_detector.bin', 'context-runtime/encoding/'+VOCAB]
    for name in required:
        if not (app/name).is_file() or not (app/name).stat().st_size:
            raise RuntimeError(f'Missing required application file: {name}')
    inventory = work/'files.tsv'
    with inventory.open('w', encoding='utf-8', newline='\n') as out:
        out.write(f'{release.APP_ID}\n{version}\n')
        for file in sorted(app.rglob('*')):
            if file.is_file():
                with file.open('rb') as stream:
                    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                out.write(f'{digest}\t{file.stat().st_size}\t{file.relative_to(app)}\n')
    framework = Path(os.environ['SystemRoot'])/'Microsoft.NET'/'Framework64'/'v4.0.30319'
    subprocess.run([str(framework/'csc.exe'), '/nologo', '/noconfig', '/optimize+', '/target:winexe',
                    '/platform:x64', '/codepage:65001', '/out:'+str(work/'AstraSetup.exe'),
                    '/resource:'+str(inventory)+',files.tsv',
                    *['/reference:'+str(framework/(name+'.dll')) for name in
                      ('System', 'System.Core', 'System.Security', 'System.Web.Extensions')],
                    *(['/define:TEST'] if test else []), str(HERE/'windows'/'InstallTransaction.cs')], check=True)


def compile_setup(work, app, output, test, version, *, delta_from=None):
    nsis = os.environ.get('MAKENSIS') or shutil.which('makensis')
    if not nsis:
        cache = Path(os.environ['LOCALAPPDATA'])/'electron-builder'/'Cache'
        nsis = next(cache.glob('nsis-*/nsis-*/makensis.exe'), None)
    if not nsis:
        raise RuntimeError('Set MAKENSIS to the full path of Unicode NSIS 3 makensis.exe')
    # 两种包共用完整清单、事务助手和卸载器，只有安装数据段不同。
    if not delta_from:
        build_transaction(work, app, test, version)
    # 增量包可能复用已有启动器，登录入口以目标完整清单为准。
    launcher = 'AstraLauncher.exe' in inventory(work, version)
    subprocess.run([str(nsis), '/V2', '/INPUTCHARSET', 'UTF8', '/DVERSION='+version,
                    '/DWINVERSION=' + '.'.join(map(str, windows_version(version))),
                    '/DID='+release.APP_ID, '/DWORK='+str(work), '/DOUTPUT='+str(output),
                    *(['/DRUST_LAUNCHER'] if launcher else []),
                    *(['/DDELTA_FROM='+delta_from, '/DDELTA_FILES='+str(app)] if delta_from else []),
                    *(['/DTEST'] if test else []), str(HERE/'windows'/'setup.nsi')], check=True)


def asset(path):
    with path.open('rb') as stream:
        return dict(file=path.name, size=path.stat().st_size,
                    sha256=hashlib.file_digest(stream, 'sha256').hexdigest())


def inventory(work, version):
    lines = (work/'files.tsv').read_text(encoding='utf8').splitlines()
    if lines[:2] != [release.APP_ID, version]:
        raise ValueError('Wrong installer inventory')
    return {name: (digest, size) for digest, size, name in (line.split('\t') for line in lines[2:])}


def build_delta(target, app, test, version, baselines, output):
    before = {d.name: inventory(d/'work', d.name) for d in baselines}
    after = inventory(target/'work', version)
    with tempfile.TemporaryDirectory(dir=target/'work') as tmp:
        changed = Path(tmp)
        # 兼容包只带各基线变化文件的并集。所有来源都相同的文件必须由旧版提供。
        reused = 0
        for file in app.rglob('*'):
            if file.is_file():
                rel = file.relative_to(app)
                if all(after[str(rel)] == files.get(str(rel)) for files in before.values()):
                    reused += 1
                    continue
                (changed/rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, changed/rel)
        if not reused:
            raise ValueError('Cannot build a delta without reusable files')
        compile_setup(target/'work', changed, output, test, version, delta_from=','.join(before))
    print(output.name, 'reused', reused, 'changed', len(after)-reused, flush=True)
    return asset(output)


def main():
    parser = argparse.ArgumentParser()
    channel = parser.add_mutually_exclusive_group()
    channel.add_argument('--test-version', help='Isolated loopback test installer only')
    channel.add_argument('--beta-version', help='Signed Beta prerelease, e.g. 1.3.1-beta.1')
    parser.add_argument('--delta-from', action='append', help='Repeat for each source version. First is the legacy delta.')
    parser.add_argument('--rust-capture', action=argparse.BooleanOptionalAction, default=True,
                        help='Bundle Rust with C# fallback (default). Disable only for C# diagnostics.')
    parser.add_argument('--rust-launcher', action='store_true', help='Use AstraLauncher for login supervision')
    parser.add_argument('--rust-token', action='store_true', help='Use compact o200k_base counting with tiktoken fallback')
    parser.add_argument('--rust-sky', action='store_true', help='Bundle the offline star table and Rust sky projector')
    args = parser.parse_args()
    test = args.test_version is not None
    version = args.test_version if test else args.beta_version if args.beta_version is not None else release.VERSION
    beta = bool(release.BETA_VERSION.fullmatch(version))
    if args.beta_version is not None and not beta:
        parser.error('Expected X.Y.Z-beta.N with N starting at 1')
    if not test and args.beta_version is None and beta:
        parser.error('Use --beta-version for prereleases')
    if not beta and not release.STABLE_VERSION.fullmatch(version):
        parser.error('Expected X.Y.Z or X.Y.Z-beta.N')
    if not test and not beta:
        if not re.search(rf'^\*\*Windows x64\*\* .* v{re.escape(version)}$', (ROOT/'README.md').read_text(encoding='utf-8'), re.M):
            raise ValueError('Version mismatch in README.md')
        for file in (HUD/'plugin.json', HUD/'.codex-plugin'/'plugin.json'):
            if json.loads(file.read_text(encoding='utf-8'))['version'] != version:
                raise ValueError(f'Version mismatch in {file}')
    if test:
        release.APP_ID += '-Test'
    subprocess.run([sys.executable, '-s', str(ROOT/'tools/prepare_dubias.py'), '--check'], check=True)
    signer = publisher.key(test, create=test)
    public = publisher.public(signer)
    if not test and public != release.PUBLIC_KEY:
        raise ValueError('The local signing key does not match the pinned publisher key')
    if not local_encoder():
        raise RuntimeError('Prepare the vocabulary before building')
    root = Path(os.environ.get('ASTRA_TEST_DIST', HERE/'dist'/'test')) if test else HERE/'dist'/('beta' if beta else 'stable')
    target = root.resolve()/version
    # 测试包只读测试目录。正式与内测共享应用 ID，可分别从两个频道选取基线。
    sources = {}
    defaults = []
    for channel_name, pattern in [('stable', release.STABLE_VERSION), ('beta', release.BETA_VERSION)]:
        folder = target.parent if test else HERE/'dist'/channel_name
        if not folder.is_dir():
            continue
        for d in folder.iterdir():
            if (pattern.fullmatch(d.name) and Version(d.name) < Version(version)
                    and (d/'work/files.tsv').is_file() and (d/release.MANIFEST).is_file()):
                sources[d.name] = d
        matches = [v for v in sources if pattern.fullmatch(v)]
        if matches:
            defaults.append(max(matches, key=Version))
    selected = list(dict.fromkeys(args.delta_from or defaults))
    if any(old not in sources for old in selected):
        parser.error('Expected earlier builds with manifests and work/files.tsv')
    if beta and not selected:
        parser.error('Beta requires at least one previous build for delta updates')
    work = target/'work'
    output = target/release.filename(version)
    app = freeze(work, version, test, public, rust_capture=args.rust_capture,
                 rust_launcher=args.rust_launcher, rust_token=args.rust_token, rust_sky=args.rust_sky)
    if beta:
        # 旧客户端按标准文件名发现更新。该文件仍为增量，不能新装。
        build_transaction(work, app, test, version)
        primary = build_delta(target, app, test, version, [sources[v] for v in selected], output)
    else:
        compile_setup(work, app, output, test, version)
        primary = asset(output)
    item = dict(version=version, repo=release.REPOSITORY, **primary)
    if beta:
        item.update(channel=release.BETA_BRANCH, delta_only=True, compat_from=selected)
    deltas = []
    for old in selected:
        path = target/release.delta_filename(old, version)
        delta = {'from':old, **build_delta(target, app, test, version, [sources[old]], path)}
        if beta or delta['size'] < item['size']:
            deltas.append(delta)
            print(delta)
    if deltas:
        item['delta'] = deltas[0]
        item['deltas'] = deltas
    signature = base64.b64encode(signer.sign(canonical(item))).decode('ascii')
    manifest = json.dumps(dict(release=item, signature=signature), indent=2).encode('ascii')
    if len(manifest) >= 16384:
        parser.error('Too many sources for the 16 KiB update manifest')
    (target/release.MANIFEST).write_bytes(manifest)
    print(output, item['sha256'])


if __name__ == '__main__':
    main()
