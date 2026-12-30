"""Tests for the browser login rate limiter."""

import unittest
from unittest.mock import patch

from gpu_tuner.login_limit import LoginLimiter


class LoginLimiterTests(unittest.TestCase):

    def test_five_attempts_allowed_then_blocked(self):
        limiter = LoginLimiter()

        for _ in range(5):
            self.assertTrue(limiter.allow())

        self.assertFalse(limiter.allow())

    def test_attempts_expire(self):
        limiter = LoginLimiter(max_attempts=2, window_seconds=60)

        with patch("gpu_tuner.login_limit.time.monotonic", return_value=100):
            self.assertTrue(limiter.allow())
            self.assertTrue(limiter.allow())
            self.assertFalse(limiter.allow())

        with patch("gpu_tuner.login_limit.time.monotonic", return_value=160):
            self.assertTrue(limiter.allow())

    def test_clients_have_independent_buckets(self):
        limiter = LoginLimiter(max_attempts=2)

        self.assertTrue(limiter.allow("192.0.2.1"))
        self.assertTrue(limiter.allow("192.0.2.1"))
        self.assertFalse(limiter.allow("192.0.2.1"))
        self.assertTrue(limiter.allow("192.0.2.2"))

    def test_reset_clears_one_client(self):
        limiter = LoginLimiter(max_attempts=1)
        self.assertTrue(limiter.allow("192.0.2.1"))
        self.assertFalse(limiter.allow("192.0.2.1"))
        limiter.reset("192.0.2.1")
        self.assertTrue(limiter.allow("192.0.2.1"))

    def test_instances_are_independent(self):
        first = LoginLimiter(max_attempts=1)
        second = LoginLimiter(max_attempts=1)

        self.assertTrue(first.allow())
        self.assertFalse(first.allow())
        self.assertTrue(second.allow())


if __name__ == "__main__":
    unittest.main()
