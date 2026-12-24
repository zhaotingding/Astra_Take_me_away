"""Stable desktop release channel. The isolated build substitutes a different key and URL."""
VERSION = '1.2.4'
REPOSITORY = 'zhaotingding/Astra_Take_me_away'
PUBLIC_KEY = 'drTjAQFYyccQfJ+/nWT5k2dR1caclN3Ilgxb/Fn8zAQ='
TEST = False
HOMEPAGE = f'https://github.com/{REPOSITORY}'
BASE = f'{HOMEPAGE}/releases'
APP_ID = 'Astra_Take_me_away' + ('-Test' if TEST else '')
MANIFEST = 'astra-windows-x64.json'


def filename(version):
    return f'{APP_ID}-{version}-windows-x64.exe'
