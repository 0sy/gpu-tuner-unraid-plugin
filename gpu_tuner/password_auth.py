"""Password hashing for GPU Tuner WebUI authentication."""

import hashlib
import hmac
import os

SALT_BYTES = 16
KEY_BYTES = 32
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_PREFIX = "scrypt"
PBKDF2_PREFIX = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 600_000
PBKDF2_MIN_ITERATIONS = 100_000
PBKDF2_MAX_ITERATIONS = 2_000_000


def _scrypt_available():
    return callable(getattr(hashlib, "scrypt", None))


def validate_password(password):
    if not isinstance(password, str):
        raise ValueError("Password must be text")

    if not 12 <= len(password) <= 1024:
        raise ValueError("Password must contain 12 to 1024 characters")

    if "\x00" in password:
        raise ValueError("Password must not contain NUL characters")

    return password


def hash_password(password):
    """Generate a salted password hash; never persist plaintext."""
    validate_password(password)

    salt = os.urandom(SALT_BYTES)
    password_bytes = password.encode("utf-8")

    if _scrypt_available():
        key = hashlib.scrypt(
            password_bytes,
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=KEY_BYTES,
        )
        return f"{SCRYPT_PREFIX}${salt.hex()}${key.hex()}"

    # Some Python builds (including Unraid's) ship without hashlib.scrypt.
    key = hashlib.pbkdf2_hmac(
        "sha256",
        password_bytes,
        salt,
        PBKDF2_ITERATIONS,
        dklen=KEY_BYTES,
    )
    return f"{PBKDF2_PREFIX}${PBKDF2_ITERATIONS}${salt.hex()}${key.hex()}"


def _valid_salt_and_key(salt_hex, key_hex):
    if len(salt_hex) != SALT_BYTES * 2 or len(key_hex) != KEY_BYTES * 2:
        return False

    try:
        bytes.fromhex(salt_hex)
        bytes.fromhex(key_hex)
    except ValueError:
        return False

    return True


def valid_password_hash(stored):
    """Validate the complete stored hash format without hashing a password."""
    if not isinstance(stored, str):
        return False

    parts = stored.split("$")
    if parts[0] == SCRYPT_PREFIX:
        if len(parts) != 3:
            return False
        return _valid_salt_and_key(*parts[1:])

    if parts[0] == PBKDF2_PREFIX:
        if len(parts) != 4:
            return False
        iterations_text, salt_hex, key_hex = parts[1:]
        if not (iterations_text.isascii() and iterations_text.isdigit()):
            return False
        iterations = int(iterations_text)
        if not (
            PBKDF2_MIN_ITERATIONS
            <= iterations
            <= PBKDF2_MAX_ITERATIONS
        ):
            return False
        return _valid_salt_and_key(salt_hex, key_hex)

    return False


def verify_password(password, stored):
    """Verify a password against a stored hash."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    if not valid_password_hash(stored):
        return False

    try:
        parts = stored.split("$")
        password_bytes = password.encode("utf-8")

        if parts[0] == SCRYPT_PREFIX:
            if not _scrypt_available():
                return False
            salt = bytes.fromhex(parts[1])
            expected = bytes.fromhex(parts[2])
            actual = hashlib.scrypt(
                password_bytes,
                salt=salt,
                n=SCRYPT_N,
                r=SCRYPT_R,
                p=SCRYPT_P,
                dklen=KEY_BYTES,
            )
        else:
            iterations = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected = bytes.fromhex(parts[3])
            actual = hashlib.pbkdf2_hmac(
                "sha256",
                password_bytes,
                salt,
                iterations,
                dklen=KEY_BYTES,
            )

        return hmac.compare_digest(actual, expected)

    except (ValueError, TypeError, UnicodeError):
        return False
