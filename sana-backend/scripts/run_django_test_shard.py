#!/usr/bin/env python
"""Run a deterministic shard of the complete Django test suite.

Every discovered test case is assigned to exactly one shard using its stable
unittest ID. Each shard still uses Django's normal database setup, checks,
parallel test execution, and teardown.
"""
import argparse
import hashlib
import os
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sana_core.test_settings")

import django
from django.test.runner import DiscoverRunner, partition_suite_by_case


def iter_test_cases(suite):
    """Yield leaf test cases from Django's possibly nested test suites."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_test_cases(item)
        else:
            yield item


class ShardedDiscoverRunner(DiscoverRunner):
    def __init__(self, *args, shard_index, shard_count, **kwargs):
        self.shard_index = shard_index
        self.shard_count = shard_count
        super().__init__(*args, **kwargs)

    def build_suite(self, test_labels=None, **kwargs):
        requested_parallel = self.parallel
        self.parallel = 0
        try:
            complete_suite = super().build_suite(test_labels, **kwargs)
        finally:
            self.parallel = requested_parallel
        all_tests = list(iter_test_cases(complete_suite))
        test_ids = [test.id() for test in all_tests]

        if not all_tests:
            raise RuntimeError("Django discovered no tests; refusing an empty shard.")
        if len(test_ids) != len(set(test_ids)):
            raise RuntimeError("Django discovered duplicate test IDs; refusing to shard.")

        selected = []
        for test in all_tests:
            digest = hashlib.sha256(test.id().encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:8], byteorder="big") % self.shard_count
            if bucket == self.shard_index:
                selected.append(test)

        if not selected:
            raise RuntimeError(
                f"Shard {self.shard_index}/{self.shard_count} contains no tests."
            )

        print(
            f"Django test shard {self.shard_index + 1}/{self.shard_count}: "
            f"{len(selected)} of {len(all_tests)} discovered tests"
        )
        suite = self.test_suite(selected)
        if requested_parallel > 1:
            subsuites = partition_suite_by_case(suite)
            processes = min(requested_parallel, len(subsuites))
            self.parallel = processes
            if processes > 1:
                suite = self.parallel_test_suite(
                    subsuites,
                    processes,
                    self.failfast,
                    self.debug_mode,
                    self.buffer,
                )
        else:
            self.parallel = 0
        return suite


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard-index", type=int, required=True)
    parser.add_argument("--shard-count", type=int, required=True)
    parser.add_argument("--parallel", type=int, default=2)
    args = parser.parse_args()

    if args.shard_count < 2:
        parser.error("--shard-count must be at least 2")
    if not 0 <= args.shard_index < args.shard_count:
        parser.error("--shard-index must be between 0 and shard-count - 1")
    if args.parallel < 1:
        parser.error("--parallel must be at least 1")

    django.setup()
    runner = ShardedDiscoverRunner(
        verbosity=2,
        interactive=False,
        parallel=args.parallel,
        shard_index=args.shard_index,
        shard_count=args.shard_count,
    )
    failures = runner.run_tests([])
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
