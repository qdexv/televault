from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

_AES_ENCRYPT = ctypes.c_int(1)
_AES_DECRYPT = ctypes.c_int(0)
_AES_MAXNR = 14

class _AESKey(ctypes.Structure):
    _fields_ = [
        ("rd_key", ctypes.c_uint32 * (4 * (_AES_MAXNR + 1))),
        ("rounds", ctypes.c_uint),
    ]

def _find_libcrypto() -> ctypes.CDLL | None:
    candidates = [
        Path(sys.base_prefix) / "DLLs" / "libcrypto-3.dll",
        Path(sys.base_prefix) / "DLLs" / "libcrypto-3-x64.dll",
        Path(sys.prefix) / "DLLs" / "libcrypto-3.dll",
        Path(sys.executable).parent / "_internal" / "libcrypto-3.dll",
        Path(sys.executable).parent / "libcrypto-3.dll",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "libcrypto-3.dll")
    for path in candidates:
        if path.exists():
            try:
                dll = ctypes.CDLL(str(path))
                if (
                    hasattr(dll, "AES_ige_encrypt")
                    and hasattr(dll, "AES_set_encrypt_key")
                    and hasattr(dll, "AES_set_decrypt_key")
                ):
                    return dll
            except OSError:
                continue
    return None

_LIBCRYPTO = _find_libcrypto()

def openssl_encrypt_ige(plain_text: bytes, key: bytes, iv: bytes) -> bytes:
    assert _LIBCRYPTO is not None
    padding = len(plain_text) % 16
    if padding:
        plain_text = plain_text + os.urandom(16 - padding)
    n = len(plain_text)
    aes_key = _AESKey()
    kbuf = (ctypes.c_ubyte * len(key)).from_buffer_copy(key)
    ivbuf = (ctypes.c_ubyte * len(iv)).from_buffer_copy(iv)
    inbuf = (ctypes.c_ubyte * n).from_buffer_copy(plain_text)
    outbuf = (ctypes.c_ubyte * n)()
    _LIBCRYPTO.AES_set_encrypt_key(kbuf, ctypes.c_int(8 * len(key)), ctypes.byref(aes_key))
    _LIBCRYPTO.AES_ige_encrypt(
        inbuf,
        outbuf,
        ctypes.c_size_t(n),
        ctypes.byref(aes_key),
        ivbuf,
        _AES_ENCRYPT,
    )
    return ctypes.string_at(outbuf, n)

def openssl_decrypt_ige(cipher_text: bytes, key: bytes, iv: bytes) -> bytes:
    assert _LIBCRYPTO is not None
    n = len(cipher_text)
    aes_key = _AESKey()
    kbuf = (ctypes.c_ubyte * len(key)).from_buffer_copy(key)
    ivbuf = (ctypes.c_ubyte * len(iv)).from_buffer_copy(iv)
    inbuf = (ctypes.c_ubyte * n).from_buffer_copy(cipher_text)
    outbuf = (ctypes.c_ubyte * n)()
    _LIBCRYPTO.AES_set_decrypt_key(kbuf, ctypes.c_int(8 * len(key)), ctypes.byref(aes_key))
    _LIBCRYPTO.AES_ige_encrypt(
        inbuf,
        outbuf,
        ctypes.c_size_t(n),
        ctypes.byref(aes_key),
        ivbuf,
        _AES_DECRYPT,
    )
    return ctypes.string_at(outbuf, n)

def install_fast_aes_ige() -> str:
    try:
        import cryptg
        return "cryptg"
    except ImportError:
        pass

    from telethon.crypto import aes as tl_aes
    from telethon.crypto import libssl as tl_libssl

    if tl_libssl.encrypt_ige is not None and tl_libssl.decrypt_ige is not None:
        return "openssl"

    if _LIBCRYPTO is not None:
        tl_libssl.encrypt_ige = openssl_encrypt_ige
        tl_libssl.decrypt_ige = openssl_decrypt_ige
        tl_aes.libssl = tl_libssl
        return "openssl (libcrypto-3)"

    return "pyaes (slow fallback)"
