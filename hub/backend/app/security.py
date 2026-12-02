import hashlib
import hmac
import secrets

from pwdlib import PasswordHash

password_hash = PasswordHash.recommended()

# Verified against when the account does not exist, to keep timing similar.
DUMMY_PASSWORD_HASH = password_hash.hash("dummy-password-for-timing")

SERVICE_KEY_PREFIX = "hubk_"


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return password_hash.verify(plain_password, hashed_password)


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def digest_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_verification_code() -> str:
    return "".join(str(secrets.randbelow(10)) for _ in range(6))


def digest_verification_code(
    *, code: str, normalized_email: str, purpose: str, key: str
) -> str:
    message = b"".join(
        len(encoded).to_bytes(4, "big") + encoded
        for field in (code, normalized_email, purpose)
        for encoded in [field.encode("utf-8")]
    )
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def compare_verification_code(
    *, code: str, stored_digest: str, normalized_email: str, purpose: str, key: str
) -> bool:
    calculated = digest_verification_code(
        code=code,
        normalized_email=normalized_email,
        purpose=purpose,
        key=key,
    )
    return hmac.compare_digest(calculated, stored_digest)


def generate_service_key() -> str:
    return f"{SERVICE_KEY_PREFIX}{secrets.token_urlsafe(32)}"


def digest_service_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()
