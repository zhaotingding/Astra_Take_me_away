"""Build the per-user NSIS installer and sign the matching stable-channel manifest."""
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
from urllib.request import urlopen

from PIL import Image, ImageDraw
import publisher

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HUD = ROOT/'hud'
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


def freeze(work, version, test, pub):
    src = work/'src'
    src.mkdir(parents=True, exist_ok=True)
    for file in HUD.glob('*.py'):
        shutil.copy2(file, src)
    channel = (HUD/'release.py').read_text(encoding='utf-8')
    if test:
        shutil.copy2(HERE/'test_driver.py', src)
        for name, value in [('TEST', True), ('PUBLIC_KEY', pub), ('VERSION', version)]:
            channel, count = re.subn(rf'^{name} = .*$', f'{name} = {value!r}', channel, flags=re.M)
            if count != 1:
                raise ValueError(f'Missing or duplicate release assignment: {name}')
        channel += "\nBASE = 'http://127.0.0.1:49261/releases'\n"
    (src/'release.py').write_text(channel, encoding='utf-8')
    capture = build_capture(work)
    icon(work/'astra.ico')
    nums = tuple(map(int, version.split('.'))) + (0,)
    info = dict(FileDescription='Astra Take Me Away', ProductName='Astra Take Me Away',
                OriginalFilename='AstraHUD.exe', FileVersion=version, ProductVersion=version)
    strings = ','.join(f'StringStruct({k!r},{v!r})' for k,v in info.items())
    (work/'version.txt').write_text(f"""VSVersionInfo(ffi=FixedFileInfo(filevers={nums},prodvers={nums},
 mask=63,flags=0,OS=262148,fileType=1,subtype=0,date=(0,0)),
 kids=[StringFileInfo([StringTable('040904B0',[{strings}])]),
 VarFileInfo([VarStruct('Translation',[1033,1200])])])""")
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--windowed', '--onedir',
                    '--name', 'AstraHUD', '--icon', 'astra.ico', '--version-file', 'version.txt',
                    '--hidden-import', 'tiktoken_ext.openai_public', '--add-data', 'astra.ico:.',
                    '--log-level', 'WARN',
                    '--exclude-module', 'tkinter', '--exclude-module', 'tk_hud',
                    '--exclude-module', 'PySide6.QtWebEngineCore', str(src/'desktop.py')], cwd=work, check=True)
    app = work/'dist'/'AstraHUD'
    if any((app/'_internal'/name).exists() for name in ('_tkinter.pyd', '_tk_data', '_tcl_data')):
        raise RuntimeError('Unexpected Tcl/Tk dependencies in the Qt distribution')
    shutil.copy2(capture, app/'_internal'/capture.name)
    dubias = ROOT/'dubias'
    shutil.copytree(dubias/'node_modules', app/'dubias'/'node_modules')
    for name in ('node.exe', 'modelbank.cjs', 'NODE-LICENSE.txt', 'LICENSE.lmfpd', 'package.json', 'package-lock.json'):
        shutil.copy2(dubias/name, app/'dubias')
    vocab = ROOT/'context-runtime'/'encoding'/VOCAB
    (app/'context-runtime'/'encoding').mkdir(parents=True)
    shutil.copy2(vocab, app/'context-runtime'/'encoding')
    shutil.copy2(HUD/'LICENSE', app/'LICENSE')
    shutil.copy2(ROOT/'使用说明.md', app)
    licenses = app/'licenses'
    licenses.mkdir()
    for name, sha in [('LGPL-3.0-only', 'da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768'),
                      ('GPL-3.0-only', '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903')]:
        text = work/(name+'.txt')
        license_text(text, 'https://raw.githubusercontent.com/qt/qtbase/dev/LICENSES/'+text.name, sha)
        shutil.copy2(text, licenses)
    shutil.copy2(HERE/'THIRD-PARTY.md', licenses)
    shutil.copy2(Path(sys.prefix)/'LICENSE_PYTHON.txt', licenses/'Python.txt')
    for package in ('PySide6-Essentials', 'shiboken6', 'tiktoken', 'cryptography', 'packaging',
                    'regex', 'requests', 'certifi', 'urllib3', 'charset_normalizer', 'idna'):
        dist = metadata.distribution(package)
        for file in dist.files or []:
            if '.dist-info' in str(file) and 'license' in file.name.lower():
                shutil.copy2(dist.locate_file(file), licenses/(package+'-'+file.name))
    return app


def build_transaction(work, app, test, version):
    # One version-specific inventory for staging, rollback, retirement and uninstall.
    # Keep it inside the helper so extraction cannot silently replace the reference.
    required = ['AstraHUD.exe', '_internal/AstraCapture.exe', '_internal/base_library.zip',
                f'_internal/python{sys.version_info.major}{sys.version_info.minor}.dll',
                '_internal/PySide6/Qt6Core.dll', '_internal/PySide6/Qt6Widgets.dll',
                '_internal/PySide6/plugins/platforms/qwindows.dll', 'dubias/node.exe',
                'dubias/modelbank.cjs', 'context-runtime/encoding/'+VOCAB]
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


def compile_setup(work, app, output, test, version):
    nsis = os.environ.get('MAKENSIS') or shutil.which('makensis')
    if not nsis:
        cache = Path(os.environ['LOCALAPPDATA'])/'electron-builder'/'Cache'
        nsis = next(cache.glob('nsis-*/nsis-*/makensis.exe'), None)
    if not nsis:
        raise RuntimeError('Set MAKENSIS to the full path of Unicode NSIS 3 makensis.exe')
    build_transaction(work, app, test, version)
    subprocess.run([str(nsis), '/V2', '/INPUTCHARSET', 'UTF8', '/DVERSION='+version,
                    '/DID='+release.APP_ID, '/DWORK='+str(work), '/DOUTPUT='+str(output),
                    *(['/DTEST'] if test else []), str(HERE/'windows'/'setup.nsi')], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--test-version', help='Isolated loopback test installer only')
    args = parser.parse_args()
    test = args.test_version is not None
    version = args.test_version if test else release.VERSION
    if not re.fullmatch(r'(?:0|[1-9]\d{0,3})(?:\.(?:0|[1-9]\d{0,3})){2}', version):
        raise ValueError('Expected a stable three-part version number')
    if not test:
        if not re.search(rf'^\*\*Windows x64\*\* .* v{re.escape(version)}$', (ROOT/'README.md').read_text(encoding='utf-8'), re.M):
            raise ValueError('Version mismatch in README.md')
        for file in (HUD/'plugin.json', HUD/'.codex-plugin'/'plugin.json'):
            if json.loads(file.read_text(encoding='utf-8'))['version'] != version:
                raise ValueError(f'Version mismatch in {file}')
    else:
        release.APP_ID += '-Test'
    # npm ci 会还原上游包，避免把缺少抽检隔离参数的 CLI 打进安装包。
    subprocess.run(['git', 'apply', '--reverse', '--check', '--directory=dubias/node_modules/lmfpd',
                    'dubias/lmfpd-codex.patch'], cwd=ROOT, check=True)
    signer = publisher.key(test, create=test)
    public = publisher.public(signer)
    if not test and public != release.PUBLIC_KEY:
        raise ValueError('The local signing key does not match the pinned publisher key')
    license_text(ROOT/'dubias'/'NODE-LICENSE.txt',
                 'https://raw.githubusercontent.com/nodejs/node/v24.11.1/LICENSE',
                 '537308465103a306d0e3eecf42632b4ff1b48aaaec044e9fc10a78c81fd00b34')
    if not local_encoder():
        raise RuntimeError('Prepare the vocabulary, Dubias and Node license before building')
    root = Path(os.environ.get('ASTRA_TEST_DIST', HERE/'dist'/'test')) if test else HERE/'dist'/'stable'
    target = root.resolve()/version
    work = target/'work'
    output = target/release.filename(version)
    app = freeze(work, version, test, public)
    compile_setup(work, app, output, test, version)
    with output.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    item = dict(version=version, repo=release.REPOSITORY, file=output.name, size=output.stat().st_size, sha256=digest)
    signature = base64.b64encode(signer.sign(canonical(item))).decode('ascii')
    (target/release.MANIFEST).write_text(json.dumps(dict(release=item, signature=signature), indent=2))
    print(output, digest)


if __name__ == '__main__':
    main()
