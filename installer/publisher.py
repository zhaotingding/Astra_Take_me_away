"""Local release signing. Only the public key goes into the desktop build."""
import base64
import ctypes as ct
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class Blob(ct.Structure):
    _fields_ = [('size', ct.c_uint32), ('data', ct.c_void_p)]


def dpapi(value, protect):
    data = ct.create_string_buffer(value)
    source = Blob(len(value), ct.addressof(data))
    result = Blob()
    api = ct.windll.crypt32
    transform = api.CryptProtectData if protect else api.CryptUnprotectData
    transform.argtypes = [ct.POINTER(Blob), ct.c_wchar_p if protect else ct.POINTER(ct.c_wchar_p),
                          ct.POINTER(Blob), ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.POINTER(Blob)]
    transform.restype = ct.c_int
    free = ct.windll.kernel32.LocalFree
    free.argtypes = [ct.c_void_p]
    free.restype = ct.c_void_p
    if not transform(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
        raise ct.WinError()
    try:
        return ct.string_at(result.data, result.size)
    finally:
        free(result.data)


def key(test=False, create=False):
    path = Path.home() / '.astra-publisher' / ('test.dpapi' if test else 'release.dpapi')
    if create and not path.exists():
        path.parent.mkdir(exist_ok=True)
        secret = Ed25519PrivateKey.generate().private_bytes_raw()
        with path.open('xb') as file:
            file.write(dpapi(secret, True))
    return Ed25519PrivateKey.from_private_bytes(dpapi(path.read_bytes(), False))


def public(signer):
    return base64.b64encode(signer.public_key().public_bytes_raw()).decode('ascii')


if __name__ == '__main__':
    print(public(key(create=True)))
