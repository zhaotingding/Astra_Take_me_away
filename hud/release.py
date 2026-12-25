"""Stable desktop release channels. Windows and macOS evolve version numbers independently."""
import platform
import sys

WINDOWS_VERSION = '1.2.6'
MACOS_VERSION = '0.1.0'
VERSION = MACOS_VERSION if sys.platform == 'darwin' else WINDOWS_VERSION
REPOSITORY = 'zhaotingding/Astra_Take_me_away'
PUBLIC_KEY = 'drTjAQFYyccQfJ+/nWT5k2dR1caclN3Ilgxb/Fn8zAQ='
TEST = False
HOMEPAGE = f'https://github.com/{REPOSITORY}'
BASE = f'{HOMEPAGE}/releases'
APP_ID = 'Astra_Take_me_away' + ('-Test' if TEST else '')


def macos_arch(machine=None):
    raw = (machine or platform.machine()).lower()
    if raw in ('arm64', 'aarch64'):
        return 'arm64'
    if raw in ('x86_64', 'amd64'):
        return 'x64'
    return raw or 'arm64'


def manifest_name(*, platform_name=None, machine=None):
    if (platform_name or sys.platform) == 'darwin':
        return f'astra-macos-{macos_arch(machine)}.json'
    return 'astra-windows-x64.json'


MANIFEST = manifest_name()


def filename(version, *, platform_name=None, machine=None):
    if (platform_name or sys.platform) == 'darwin':
        return f'{APP_ID}-{version}-macos-{macos_arch(machine)}.dmg'
    return f'{APP_ID}-{version}-windows-x64.exe'


def manifest_url(*, platform_name=None, machine=None):
    target_platform = platform_name or sys.platform
    name = manifest_name(platform_name=target_platform, machine=machine)
    if target_platform == 'darwin':
        return f'{BASE}/download/macos-latest/{name}'
    return f'{BASE}/latest/download/{name}'


def download_url(version, file, *, platform_name=None):
    if (platform_name or sys.platform) == 'darwin':
        return f'{BASE}/download/macos-v{version}/{file}'
    return f'{BASE}/download/v{version}/{file}'
