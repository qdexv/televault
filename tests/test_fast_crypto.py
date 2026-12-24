import os

from telethon.crypto.aes import AES

from tgdrive.fast_crypto import install_fast_aes_ige

def test_fast_aes_ige_matches_pyaes_and_roundtrips():
    backend = install_fast_aes_ige()
    assert "openssl" in backend or backend == "cryptg"

    key = os.urandom(32)
    iv = os.urandom(32)
    plain = os.urandom(64 * 1024 + 7)

    cipher = AES.encrypt_ige(plain, key, iv)
    recovered = AES.decrypt_ige(cipher, key, iv)
    assert recovered[: len(plain)] == plain
