import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

import _util  # noqa: F401

from better_posture_win import store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "state", "baselines.json")

    def test_round_trip(self):
        self.assertTrue(store.write_json_atomic(self.path, json.dumps({"seated": {"a": 1}})))
        self.assertEqual(store.read_json(self.path, {}), {"seated": {"a": 1}})

    def test_rejects_non_object_documents_and_keeps_old_file(self):
        store.write_json_atomic(self.path, '{"ok": true}')
        for bad in ("not json", "[1, 2]", "null", ""):
            self.assertFalse(store.write_json_atomic(self.path, bad))
        self.assertEqual(store.read_json(self.path, {}), {"ok": True})

    def test_missing_or_corrupt_reads_default(self):
        self.assertEqual(store.read_json(self.path, {"days": {}}), {"days": {}})
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as fh:
            fh.write("{truncated")
        self.assertEqual(store.read_json(self.path, {}), {})

    def test_failed_write_leaves_no_temp_files(self):
        store.write_json_atomic(self.path, "{}")
        with mock.patch.object(store.os, "replace", side_effect=OSError("disk full")):
            self.assertFalse(store.write_json_atomic(self.path, '{"x": 1}'))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["baselines.json"])

    def test_checked_read_distinguishes_missing_corrupt_and_unreadable(self):
        self.assertEqual(store.read_json_checked(self.path), ("missing", None))
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as fh:
            fh.write("[1]")
        self.assertEqual(store.read_json_checked(self.path), ("corrupt", None))
        with open(self.path, "wb") as fh:
            fh.write(b'{"a": "\xff\xfe"}')
        self.assertEqual(store.read_json_checked(self.path), ("corrupt", None))
        with open(self.path, "w") as fh:
            fh.write('{"a": NaN}')
        self.assertEqual(store.read_json_checked(self.path), ("corrupt", None))
        with open(self.path, "wb") as fh:
            fh.write(b'\xef\xbb\xbf{"a": 1}')
        self.assertEqual(store.read_json_checked(self.path), ("ok", {"a": 1}))
        for doc in ('{"a": 1e400}', '{"a": -1e999}', '{"a": 1%s}' % ("0" * 400)):
            with open(self.path, "w") as fh:
                fh.write(doc)
            self.assertEqual(store.read_json_checked(self.path), ("corrupt", None), doc[:12])
        with open(self.path, "w") as fh:
            fh.write('{"a": ' + "[" * 100000 + "]" * 100000 + "}")
        self.assertEqual(store.read_json_checked(self.path), ("corrupt", None))
        with mock.patch("builtins.open", side_effect=PermissionError("locked")):
            self.assertEqual(store.read_json_checked(self.path), ("error", None))

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_owner_only_permissions(self):
        store.write_json_atomic(self.path, "{}")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.path)).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
