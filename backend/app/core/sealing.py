"""Locks your Binance key so that only the sync worker can open it.

There are two sealing keys. The web API has the public one, which can lock but not open. The private
one is in a file that only the worker loads. So even someone in full control of the web API cannot
read a key that was stored earlier.
"""

from base64 import b64decode, b64encode

from nacl.public import PrivateKey, PublicKey, SealedBox
from pydantic import SecretStr


def new_private_key() -> str:
    return b64encode(bytes(PrivateKey.generate())).decode()


def public_key_of(private_key: str) -> str:
    return b64encode(bytes(PrivateKey(b64decode(private_key)).public_key)).decode()


def seal(public_key: str, secret: SecretStr) -> bytes:
    return SealedBox(PublicKey(b64decode(public_key))).encrypt(secret.get_secret_value().encode())


def unseal(private_key: SecretStr, sealed: bytes) -> SecretStr:
    box = SealedBox(PrivateKey(b64decode(private_key.get_secret_value())))
    return SecretStr(box.decrypt(sealed).decode())
