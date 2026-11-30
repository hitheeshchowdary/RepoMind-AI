
import unittest

from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from app.services.rate_limit_service import (
    RateLimitPolicy,
    RateLimitService,
)


class TestRateLimitService(unittest.TestCase):

    def setUp(self):

        self.now = 1000.0

        self.service = RateLimitService(
            max_buckets=10,
            clock=lambda: self.now,
        )

        self.policy = RateLimitPolicy(3, 60)

    def test_requests_allowed_within_limit(self):

        for _ in range(3):

            self.service.check(
                "chat",
                "user-a",
                self.policy,
            )

    def test_excess_request_rejected(self):

        for _ in range(3):

            self.service.check(
                "chat",
                "user-a",
                self.policy,
            )

        with self.assertRaises(HTTPException) as error:

            self.service.check(
                "chat",
                "user-a",
                self.policy,
            )

        self.assertEqual(
            error.exception.status_code,
            429,
        )

    def test_retry_after_header(self):

        policy = RateLimitPolicy(1, 60)

        self.service.check(
            "login",
            "user-a",
            policy,
        )

        self.now += 15

        with self.assertRaises(HTTPException) as error:

            self.service.check(
                "login",
                "user-a",
                policy,
            )

        self.assertEqual(
            error.exception.headers["Retry-After"],
            "45",
        )

    def test_window_expiration(self):

        for _ in range(3):

            self.service.check(
                "chat",
                "user-a",
                self.policy,
            )

        self.now += 60

        self.service.check(
            "chat",
            "user-a",
            self.policy,
        )

    def test_users_are_isolated(self):

        for _ in range(3):

            self.service.check(
                "chat",
                "user-a",
                self.policy,
            )

        self.service.check(
            "chat",
            "user-b",
            self.policy,
        )

    def test_operation_scopes_are_isolated(self):

        for _ in range(3):

            self.service.check(
                "chat",
                "user-a",
                self.policy,
            )

        self.service.check(
            "upload",
            "user-a",
            self.policy,
        )

    def test_rejected_requests_do_not_extend_window(self):

        policy = RateLimitPolicy(1, 60)

        self.service.check(
            "login",
            "user-a",
            policy,
        )

        self.now += 30

        with self.assertRaises(HTTPException):

            self.service.check(
                "login",
                "user-a",
                policy,
            )

        self.now += 30

        self.service.check(
            "login",
            "user-a",
            policy,
        )

    def test_multiple_rules_are_atomic(self):

        policy = RateLimitPolicy(1, 60)

        self.service.check(
            "login-ip",
            "ip-a",
            policy,
        )

        with self.assertRaises(HTTPException):

            self.service.check_many([
                ("login-account", "user-a", policy),
                ("login-ip", "ip-a", policy),
            ])

        # The rejected combined request must not
        # consume the independent account limit.

        self.service.check(
            "login-account",
            "user-a",
            policy,
        )

    def test_capacity_does_not_evict_active_limits(self):

        service = RateLimitService(
            max_buckets=1,
            clock=lambda: self.now,
        )

        policy = RateLimitPolicy(1, 60)

        service.check("chat", "user-a", policy)

        with self.assertRaises(HTTPException):

            service.check("chat", "user-b", policy)

        with self.assertRaises(HTTPException):

            service.check("chat", "user-a", policy)

    def test_expired_buckets_are_reclaimed(self):

        service = RateLimitService(
            max_buckets=1,
            clock=lambda: self.now,
        )

        policy = RateLimitPolicy(1, 60)

        service.check("chat", "user-a", policy)

        self.now += 60

        service.check("chat", "user-b", policy)

        self.assertEqual(
            len(service._buckets),
            1,
        )

    def test_concurrent_requests_respect_limit(self):

        policy = RateLimitPolicy(5, 60)

        def execute(_):

            try:

                self.service.check(
                    "chat",
                    "user-a",
                    policy,
                )

                return True

            except HTTPException as error:

                if error.status_code != 429:
                    raise

                return False

        with ThreadPoolExecutor(max_workers=10) as pool:

            results = list(
                pool.map(execute, range(30))
            )

        self.assertEqual(
            results.count(True),
            5,
        )

        self.assertEqual(
            results.count(False),
            25,
        )

    def test_invalid_policy_rejected(self):

        for limit, window in (
            (0, 60),
            (-1, 60),
            (5, 0),
            (5, -1),
        ):

            with self.subTest(limit=limit, window=window):

                with self.assertRaises(ValueError):

                    RateLimitPolicy(limit, window)

    def test_invalid_identity_rejected(self):

        for identity in ("", None, 123, "a" * 513):

            with self.subTest(identity=identity):

                with self.assertRaises(ValueError):

                    self.service.check(
                        "chat",
                        identity,
                        self.policy,
                    )


if __name__ == "__main__":
    unittest.main()
