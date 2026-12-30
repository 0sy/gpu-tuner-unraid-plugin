"""Tests for GPU Tuner WebUI password hashing and validation."""

import unittest
from unittest.mock import patch

from gpu_tuner.password_auth import (
    hash_password,
    valid_password_hash,
    validate_password,
    verify_password,
)


class PasswordAuthTests(unittest.TestCase):

    def test_hash_and_verify(self):
        password = "Example-Strong-Password-123"
        stored = hash_password(password)

        self.assertTrue(valid_password_hash(stored))
        self.assertTrue(verify_password(password, stored))
        self.assertFalse(verify_password("Wrong-Password-123", stored))
        self.assertNotIn(password, stored)

    def test_random_salts(self):
        password = "Example-Strong-Password-123"
        self.assertNotEqual(
            hash_password(password),
            hash_password(password),
        )

    def test_pbkdf2_fallback_when_scrypt_is_unavailable(self):
        password = "Example-Strong-Password-123"
        with patch("gpu_tuner.password_auth._scrypt_available", return_value=False):
            stored = hash_password(password)
            self.assertTrue(stored.startswith("pbkdf2_sha256$"))
            self.assertTrue(valid_password_hash(stored))
            self.assertTrue(verify_password(password, stored))
            self.assertFalse(verify_password("Wrong-Password-123", stored))
            self.assertNotIn(password, stored)

    def test_scrypt_hash_is_not_accepted_when_scrypt_is_unavailable(self):
        password = "Example-Strong-Password-123"
        stored = hash_password(password)
        with patch("gpu_tuner.password_auth._scrypt_available", return_value=False):
            self.assertTrue(valid_password_hash(stored))
            self.assertFalse(verify_password(password, stored))

    def test_password_requirements(self):
        for password in ("short", "", "Contains\x00NUL"):
            with self.subTest(password=repr(password)):
                with self.assertRaises(ValueError):
                    validate_password(password)

        self.assertEqual(
            validate_password("Valid-Password-123"),
            "Valid-Password-123",
        )

    def test_malformed_hashes(self):
        invalid = (
            "",
            "scrypt$",
            "scrypt$abc$def",
            "sha256$" + "00" * 16 + "$" + "00" * 32,
            "scrypt$" + "zz" * 16 + "$" + "00" * 32,
            "scrypt$" + "00" * 16 + "$" + "00" * 31,
            "scrypt$" + "00" * 16 + "$" + "00" * 32 + "$extra",
            "pbkdf2_sha256$",
            "pbkdf2_sha256$600000$" + "00" * 16,
            "pbkdf2_sha256$notint$" + "00" * 16 + "$" + "00" * 32,
            "pbkdf2_sha256$99999$" + "00" * 16 + "$" + "00" * 32,
            "pbkdf2_sha256$2000001$" + "00" * 16 + "$" + "00" * 32,
            "pbkdf2_sha256$600000$" + "zz" * 16 + "$" + "00" * 32,
            "pbkdf2_sha256$600000$" + "00" * 16 + "$" + "00" * 31,
            "pbkdf2_sha256$600000$" + "00" * 16 + "$" + "00" * 32 + "$extra",
        )

        for stored in invalid:
            with self.subTest(stored=stored):
                self.assertFalse(valid_password_hash(stored))
                self.assertFalse(verify_password("Valid-Password-123", stored))


if __name__ == "__main__":
    unittest.main()
