"""Signs requests, which proves to Binance that they come from the owner of the key."""

import hmac
from base64 import b64decode, b64encode
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from urllib.parse import quote, urlencode

from nacl.signing import SigningKey
from pydantic import SecretStr

# Every Ed25519 public key starts with these bytes when it is written in the standard form.
_PUBLIC_KEY_PREFIX = bytes.fromhex("302a300506032b6570032100")


@dataclass(frozen=True)
class ApiKey:
    key: SecretStr
    sign: Callable[[str], str] = field(repr=False)


def new_ed25519_pair() -> tuple[SecretStr, str]:
    """The private half in base64, and the public half in the form Binance asks for."""
    private = SigningKey.generate()
    public = b64encode(_PUBLIC_KEY_PREFIX + bytes(private.verify_key)).decode()
    return (
        SecretStr(b64encode(bytes(private)).decode()),
        f"-----BEGIN PUBLIC KEY-----\n{public}\n-----END PUBLIC KEY-----",
    )


def ed25519_key(api_key: SecretStr, private_key: SecretStr) -> ApiKey:
    signer = SigningKey(b64decode(private_key.get_secret_value()))
    return ApiKey(api_key, lambda text: b64encode(signer.sign(text.encode()).signature).decode())


def hmac_key(api_key: SecretStr, secret: SecretStr) -> ApiKey:
    """The older kind of key. Binance still accepts it, but calls it deprecated."""
    key = secret.get_secret_value().encode()
    return ApiKey(api_key, lambda text: hmac.new(key, text.encode(), sha256).hexdigest())


def signed(key: ApiKey, params: Mapping[str, str | int], timestamp: int, valid_for: int) -> str:
    """The question mark part of a request, with the signature at its end. Times in milliseconds."""
    query = urlencode({**params, "recvWindow": valid_for, "timestamp": timestamp})
    return f"{query}&signature={quote(key.sign(query), safe='')}"
