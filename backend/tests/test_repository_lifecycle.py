
import inspect
import threading
import unittest

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from app.services.repository_lifecycle_service import (
    RepositoryLifecycleService,
    serialize_repository,
)


class TestRepositoryLifecycle(unittest.TestCase):

    def setUp(self):

        self.repo_a = "repo_" + "a" * 32
        self.repo_b = "repo_" + "b" * 32

    def test_same_repository_uses_same_lock(self):

        first = RepositoryLifecycleService._get_lock(
            self.repo_a
        )

        second = RepositoryLifecycleService._get_lock(
            self.repo_a
        )

        self.assertIs(first, second)

    def test_lock_count_is_bounded(self):

        self.assertEqual(
            len(RepositoryLifecycleService._locks),
            256,
        )

    def test_invalid_identity_rejected(self):

        for value in ("", None, 123):

            with self.subTest(value=value):

                with self.assertRaises(ValueError):

                    with RepositoryLifecycleService.operation(
                        value
                    ):
                        pass

    def test_reentrant_operation(self):

        with RepositoryLifecycleService.operation(
            self.repo_a
        ):

            with RepositoryLifecycleService.operation(
                self.repo_a
            ):

                self.assertTrue(True)

    def test_exception_releases_lock(self):

        with self.assertRaises(RuntimeError):

            with RepositoryLifecycleService.operation(
                self.repo_a
            ):
                raise RuntimeError(
                    "Synthetic failure"
                )

        def acquire():

            with RepositoryLifecycleService.operation(
                self.repo_a
            ):
                return True

        with ThreadPoolExecutor(max_workers=1) as pool:

            self.assertTrue(
                pool.submit(acquire).result(timeout=3)
            )

    def test_same_repository_operations_serialized(self):

        entered = threading.Event()
        release = threading.Event()
        second_started = threading.Event()
        second_entered = threading.Event()

        def first():

            with RepositoryLifecycleService.operation(
                self.repo_a
            ):
                entered.set()
                release.wait(timeout=5)

        def second():

            second_started.set()

            with RepositoryLifecycleService.operation(
                self.repo_a
            ):
                second_entered.set()

        with ThreadPoolExecutor(max_workers=2) as pool:

            first_future = pool.submit(first)

            try:

                self.assertTrue(
                    entered.wait(timeout=2)
                )

                second_future = pool.submit(second)

                self.assertTrue(
                    second_started.wait(timeout=2)
                )

                self.assertFalse(
                    second_entered.wait(timeout=0.1)
                )

            finally:
                release.set()

            first_future.result(timeout=3)
            second_future.result(timeout=3)

            self.assertTrue(
                second_entered.is_set()
            )

    def test_independent_repository_operations(self):

        entered = threading.Event()
        release = threading.Event()

        first_lock = (
            RepositoryLifecycleService._get_lock(
                self.repo_a
            )
        )

        repository_b = next(
            f"repo_{index:032x}"
            for index in range(256)
            if RepositoryLifecycleService._get_lock(
                f"repo_{index:032x}"
            ) is not first_lock
        )

        def first():

            with RepositoryLifecycleService.operation(
                self.repo_a
            ):
                entered.set()
                release.wait(timeout=5)

        def second():

            with RepositoryLifecycleService.operation(
                repository_b
            ):
                return True

        with ThreadPoolExecutor(max_workers=2) as pool:

            first_future = pool.submit(first)

            try:

                self.assertTrue(
                    entered.wait(timeout=2)
                )

                self.assertTrue(
                    pool.submit(second).result(
                        timeout=2
                    )
                )

            finally:
                release.set()

            first_future.result(timeout=3)

    def test_decorator_direct_argument(self):

        @serialize_repository("repository_id")
        def execute(repository_id):
            return repository_id

        self.assertEqual(
            execute(self.repo_a),
            self.repo_a,
        )

    def test_decorator_dictionary_argument(self):

        @serialize_repository(
            "repository",
            "repository_id",
        )
        def execute(repository):
            return repository["repository_id"]

        self.assertEqual(
            execute({
                "repository_id": self.repo_a,
            }),
            self.repo_a,
        )

    def test_decorator_object_argument(self):

        @serialize_repository(
            "request",
            "repository_name",
        )
        def execute(request):
            return request.repository_name

        request = SimpleNamespace(
            repository_name=self.repo_a
        )

        self.assertEqual(
            execute(request),
            self.repo_a,
        )

    def test_decorator_preserves_signature(self):

        def original(
            repository_id: str,
            question: str = "example",
        ):
            return question

        wrapped = serialize_repository(
            "repository_id"
        )(original)

        self.assertEqual(
            inspect.signature(original),
            inspect.signature(wrapped),
        )

    def test_missing_parameter_rejected(self):

        with self.assertRaises(ValueError):

            @serialize_repository("missing")
            def execute(repository_id):
                return repository_id


if __name__ == "__main__":
    unittest.main()
