
"""Thread-safe, bounded sliding-window rate limiting."""

import math
import time

from collections import deque
from dataclasses import dataclass
from threading import Lock

from fastapi import HTTPException


@dataclass(frozen=True)
class RateLimitPolicy:

    limit: int
    window_seconds: int

    def __post_init__(self):

        if self.limit <= 0 or self.window_seconds <= 0:
            raise ValueError("Invalid rate limit policy.")


@dataclass
class RateLimitBucket:

    timestamps: deque
    policy: RateLimitPolicy


class RateLimitService:

    def __init__(
        self,
        max_buckets: int = 10000,
        clock=time.monotonic,
    ):

        if max_buckets <= 0:
            raise ValueError("Invalid bucket capacity.")

        self._max_buckets = max_buckets
        self._clock = clock
        self._lock = Lock()
        self._buckets = {}

    @staticmethod
    def _prune(bucket, now):

        cutoff = now - bucket.policy.window_seconds

        while (
            bucket.timestamps
            and bucket.timestamps[0] <= cutoff
        ):
            bucket.timestamps.popleft()

    def check_many(self, rules):

        rules = list(rules)

        if not rules:
            raise ValueError("At least one rule is required.")

        normalized = {}

        for scope, identity, policy in rules:

            if not isinstance(scope, str) or not scope:
                raise ValueError("Invalid rate limit scope.")

            if (
                not isinstance(identity, str)
                or not identity
                or len(identity) > 512
            ):
                raise ValueError("Invalid rate limit identity.")

            if not isinstance(policy, RateLimitPolicy):
                raise ValueError("Invalid rate limit policy.")

            key = (scope, identity, policy)
            normalized[key] = policy

        with self._lock:

            now = self._clock()
            retry_after = 0

            for key, policy in normalized.items():

                bucket = self._buckets.get(key)

                if bucket is None:
                    continue

                self._prune(bucket, now)

                if len(bucket.timestamps) >= policy.limit:

                    remaining = (
                        bucket.timestamps[0]
                        + policy.window_seconds
                        - now
                    )

                    retry_after = max(
                        retry_after,
                        math.ceil(remaining),
                        1,
                    )

            if retry_after:

                self._reject(retry_after)

            new_keys = [
                key
                for key in normalized
                if key not in self._buckets
            ]

            if (
                len(self._buckets) + len(new_keys)
                > self._max_buckets
            ):

                # Remove expired buckets only.
                # Never evict active rate limits.

                expired = []

                for key, bucket in self._buckets.items():

                    self._prune(bucket, now)

                    if (
                        not bucket.timestamps
                        and key not in normalized
                    ):
                        expired.append(key)

                for key in expired:
                    del self._buckets[key]

            if (
                len(self._buckets) + len(new_keys)
                > self._max_buckets
            ):

                # Fail closed when storage capacity
                # is exhausted.

                self._reject(60)

            # Consume all permitted rules atomically.

            for key, policy in normalized.items():

                bucket = self._buckets.get(key)

                if bucket is None:

                    bucket = RateLimitBucket(
                        timestamps=deque(),
                        policy=policy,
                    )

                    self._buckets[key] = bucket

                bucket.timestamps.append(now)

    def check(self, scope, identity, policy):

        self.check_many([
            (scope, identity, policy)
        ])

    @staticmethod
    def _reject(retry_after):

        raise HTTPException(
            status_code=429,
            detail=(
                "Too many requests. "
                "Please try again later."
            ),
            headers={
                "Retry-After": str(retry_after),
                "Cache-Control": "no-store",
            },
        )


# Shared limiter within the backend process.

rate_limiter = RateLimitService()


# Initial application policies.

LOGIN_IP = RateLimitPolicy(5, 60)

LOGIN_ACCOUNT = RateLimitPolicy(5, 60)

REGISTER_IP = RateLimitPolicy(5, 3600)

REPOSITORY_IMPORT = RateLimitPolicy(3, 600)

REPOSITORY_CHAT = RateLimitPolicy(10, 60)

REPOSITORY_SCAN = RateLimitPolicy(3, 600)

REPOSITORY_DELETE = RateLimitPolicy(10, 60)

REPOSITORY_READ = RateLimitPolicy(60, 60)
