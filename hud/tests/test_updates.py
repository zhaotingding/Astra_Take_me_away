"""Offline release trust boundary and stable version ordering."""
import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release
import updates


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.enterContext(patch.object(release, 'PUBLIC_KEY',
                                      base64.b64encode(self.key.public_key().public_bytes_raw())))
        self.enterContext(patch.object(release, 'VERSION', '1.0.9'))

    def manifest(self, version, **extra):
        item = dict(version=version, file=release.filename(version), repo=release.REPOSITORY,
                    size=128, sha256='0'*64)
        item.update(extra)
        sig = base64.b64encode(self.key.sign(updates.canonical(item))).decode()
        return json.dumps(dict(release=item, signature=sig))

    def test_only_newer_stable_builds(self):
        for v in ('1.0.8', '1.0.9'):
            self.assertIsNone(updates.verify(self.manifest(v)))
        self.assertEqual(updates.verify(self.manifest('1.0.10'))['version'], '1.0.10')
        for v in ('1.2.3-beta', '2.0', '01.1.0', 'v2.0.1'):
            with self.assertRaises(ValueError):
                updates.verify(self.manifest(v))

    def test_signature_owner_filename_and_size(self):
        with self.assertRaisesRegex(ValueError, '签名'):
            updates.verify(self.manifest('1.1.1').replace('1.1.1', '1.2.1'))
        for fields in [dict(repo='wrong/source'), dict(file='../other.exe'), dict(size=-1),
                       dict(size=1024**3), dict(sha256='')]:
            with self.assertRaises(ValueError):
                updates.verify(self.manifest('2.0.0', **fields))
