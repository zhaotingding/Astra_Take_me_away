"""Windows release channels. Isolated builds substitute the key and URLs."""
import re

VERSION = '1.4.2'
REPOSITORY = 'zhaotingding/Astra_Take_me_away'
PUBLIC_KEY = 'drTjAQFYyccQfJ+/nWT5k2dR1caclN3Ilgxb/Fn8zAQ='
TEST = False
RUST_CAPTURE = False
HOMEPAGE = f'https://github.com/{REPOSITORY}'
BASE = f'{HOMEPAGE}/releases'
APP_ID = 'Astra_Take_me_away' + ('-Test' if TEST else '')
MANIFEST = 'astra-windows-x64.json'
BETA_BRANCH = 'Beta'
RELEASES_API = f'https://api.github.com/repos/{REPOSITORY}/releases'
CHANNEL_BASE = f'https://raw.githubusercontent.com/{REPOSITORY}/update-channel'
STABLE_VERSION = re.compile(r'(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}')
BETA_VERSION = re.compile(STABLE_VERSION.pattern + r'-beta\.[1-9][0-9]{0,3}')


def filename(version):
    return f'{APP_ID}-{version}-windows-x64.exe'


def delta_filename(old, version):
    return f'{APP_ID}-delta-{old}-to-{version}-windows-x64.exe'
