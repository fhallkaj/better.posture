"""Windows camera backend, exercised on any OS with a fake winreg."""

import os
import sys
import unittest
from unittest import mock

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import camera_windows as cw

ZOOM = r"C:\Program Files\Zoom\bin\Zoom.exe"
PY = r"C:\Python312\python.exe"
CAM_APP = "Microsoft.WindowsCamera_8wekyb3d8bbwe"


class FakeWinreg:
    """Minimal winreg over a nested dict: {hive: {path: node}}; node = {"keys": {}, "values": {}}."""

    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, tree):
        self.tree = tree
        self.open_count = 0

    def OpenKey(self, parent, sub):
        node = self.tree.get(parent, {}).get(sub) if isinstance(parent, str) else parent["keys"].get(sub)
        if node is None:
            raise FileNotFoundError(sub)
        self.open_count += 1
        return node

    def CloseKey(self, key):
        self.open_count -= 1

    def EnumKey(self, key, i):
        names = list(key["keys"])
        if i >= len(names):
            exc = OSError("no more data")
            exc.winerror = 259  # ERROR_NO_MORE_ITEMS
            raise exc
        if names[i] is None:
            raise PermissionError("denied")
        return names[i]

    def QueryValueEx(self, key, name):
        if name not in key["values"]:
            raise FileNotFoundError(name)
        return key["values"][name], 11


def node(keys=None, **values):
    return {"keys": keys or {}, "values": values}


def store(packaged=None, nonpackaged=None):
    keys = dict(packaged or {})
    keys["NonPackaged"] = node({path.replace("\\", "#"): n for path, n in (nonpackaged or {}).items()})
    return FakeWinreg({"HKCU": {cw.WEBCAM_CONSENT_KEY: node(keys)}})


class ConsentStoreTests(unittest.TestCase):
    def test_reads_packaged_and_nonpackaged_and_closes_keys(self):
        reg = store(
            packaged={CAM_APP: node(LastUsedTimeStart=5, LastUsedTimeStop=0)},
            nonpackaged={ZOOM: node(LastUsedTimeStart=10, LastUsedTimeStop=20)},
        )
        out = cw.webcam_consumers(reg)
        self.assertIn((CAM_APP, True, 5, 0), out)
        self.assertIn((ZOOM, False, 10, 20), out)
        self.assertEqual(reg.open_count, 0)

    def test_missing_store_is_empty(self):
        self.assertEqual(cw.webcam_consumers(FakeWinreg({})), [])

    def test_missing_values_read_as_zero(self):
        reg = store(nonpackaged={ZOOM: node()})
        self.assertEqual(cw.webcam_consumers(reg), [(ZOOM, False, 0, 0)])

    def test_reads_machine_wide_entries_too(self):
        reg = FakeWinreg({"HKLM": {cw.WEBCAM_CONSENT_KEY: node({CAM_APP: node(LastUsedTimeStart=5, LastUsedTimeStop=0)})}})
        self.assertEqual(cw.webcam_consumers(reg), [(CAM_APP, True, 5, 0)])


def snapshot(procs=(), paths=None):
    """procs: [(pid, exe name)]; paths: pid -> resolved path (missing = unresolvable)."""
    paths = paths or {}
    return cw.ProcessSnapshot(list(procs), lambda pid: paths.get(pid))


ZOOM_SNAP = dict(procs=[(10, "Zoom.exe")], paths={10: ZOOM})


class InUseTests(unittest.TestCase):
    def busy(self, consumers, snap, own=(), self_holds=False):
        return cw.other_process_using_device(
            "dshow:0", self_holds=self_holds, consumers=consumers, snapshot=snap, own={p.lower() for p in own}
        )

    def test_active_running_app_is_busy(self):
        self.assertEqual(self.busy([(ZOOM, False, 10, 0)], snapshot(**ZOOM_SNAP)), "Zoom")

    def test_stopped_or_never_used_entries_are_free_without_scanning(self):
        with mock.patch.object(cw, "_process_snapshot") as scan:
            self.assertIsNone(
                cw.other_process_using_device("dshow:0", consumers=[(ZOOM, False, 10, 20), (ZOOM, False, 0, 0)], own=set())
            )
        scan.assert_not_called()

    def test_stale_entry_of_exited_app_is_free(self):
        self.assertIsNone(self.busy([(ZOOM, False, 10, 0)], snapshot([(11, "explorer.exe")], {11: "c:\\windows\\explorer.exe"})))

    def test_same_name_elsewhere_is_not_a_match(self):
        other = r"D:\portable\Zoom.exe"
        self.assertIsNone(self.busy([(ZOOM, False, 10, 0)], snapshot([(10, "Zoom.exe")], {10: other})))

    def test_unresolvable_path_counts_as_running(self):
        self.assertEqual(self.busy([(ZOOM, False, 10, 0)], snapshot([(10, "Zoom.exe")], {})), "Zoom")

    def test_without_process_list_trusts_registry(self):
        with mock.patch.object(cw, "_process_snapshot", return_value=None):
            self.assertEqual(
                cw.other_process_using_device("dshow:0", consumers=[(ZOOM, False, 10, 0)], own=set()), "Zoom"
            )

    def test_same_interpreter_is_busy_until_we_hold_the_camera(self):
        consumers = [(PY, False, 10, 0)]
        snap = snapshot([(20, "python.exe")], {20: PY})
        self.assertEqual(self.busy(consumers, snap, own=[PY]), "python")
        with mock.patch.object(cw, "_process_snapshot") as scan:
            self.assertIsNone(self.busy(consumers, None, own=[PY], self_holds=True))
        scan.assert_not_called()

    def test_host_chain_covers_a_venv_launcher(self):
        # tray(10) -> venv pythonw redirector(20) -> worker(30)
        parents = {30: 20, 20: 10, 10: 1}
        self.assertEqual(cw.host_chain(parents, 30, 20), {20})
        self.assertEqual(cw.host_chain(parents, 30, 10), {20, 10})

    def test_host_chain_ignores_non_ancestors(self):
        parents = {30: 20, 20: 10, 10: 1, 99: 10}
        self.assertEqual(cw.host_chain(parents, 30, 99), set())
        self.assertEqual(cw.host_chain(parents, 30, None), set())
        self.assertEqual(cw.host_chain({30: 20, 20: 30}, 30, 5), set())  # pid reuse loop
        self.assertEqual(cw.host_chain({5: 4, 4: 3, 3: 2, 2: 1}, 5, 1), set())  # 4 hops: too far

    def test_host_pid_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"BETTER_POSTURE_HOST_PID": "1234"}):
            self.assertEqual(cw._announced_host_pid(), 1234)
        with mock.patch.dict(os.environ, {"BETTER_POSTURE_HOST_PID": "x"}):
            self.assertIsNone(cw._announced_host_pid())

    def test_active_packaged_app_is_always_trusted(self):
        with mock.patch.object(cw, "_process_snapshot") as scan:
            self.assertEqual(self.busy([(CAM_APP, True, 5, 0)], None), "WindowsCamera")
        scan.assert_not_called()

    def test_registry_error_is_not_busy(self):
        with mock.patch.object(cw, "webcam_consumers", side_effect=OSError("denied")):
            self.assertIsNone(cw.other_process_using_device("dshow:0", snapshot=snapshot(), own=set()))

    def test_empty_device_is_not_busy(self):
        self.assertIsNone(cw.other_process_using_device("", consumers=[(ZOOM, False, 1, 0)]))


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        cw._names_cache = (-1e9, None)
        self.addCleanup(setattr, cw, "_names_cache", (-1e9, None))

    def names(self, value):
        return mock.patch.object(cw, "_directshow_names_uncached", return_value=value)

    def test_lists_named_cameras_with_unique_labels(self):
        with self.names(["Integrated Camera", "USB Cam", "USB Cam"]):
            self.assertEqual(
                cw.list_cameras(),
                [
                    {"device": "dshow:0", "name": "Integrated Camera"},
                    {"device": "dshow:1", "name": "USB Cam"},
                    {"device": "dshow:2", "name": "USB Cam (2)"},
                ],
            )

    def test_unknown_names_fall_back_to_default_camera(self):
        with self.names(None):
            self.assertEqual(cw.list_cameras(), [{"device": "dshow:0", "name": "Default camera"}])
            self.assertEqual(cw.resolve_camera_device("dshow:3"), "dshow:3")

    def test_no_cameras(self):
        with self.names([]):
            self.assertEqual(cw.list_cameras(), [])
            self.assertIsNone(cw.resolve_camera_device("auto"))

    def test_resolve(self):
        with self.names(["A", "B"]):
            self.assertEqual(cw.resolve_camera_device("auto"), "dshow:0")
            self.assertEqual(cw.resolve_camera_device("1"), "dshow:1")
            self.assertEqual(cw.resolve_camera_device("dshow:1"), "dshow:1")
            self.assertIsNone(cw.resolve_camera_device("dshow:2"))
            self.assertIsNone(cw.resolve_camera_device("/dev/video0"))

    def test_names_are_cached(self):
        with self.names(["A"]) as m:
            cw.list_cameras()
            cw.resolve_camera_device("auto")
            self.assertEqual(m.call_count, 1)


class WorkerPlatformTests(unittest.TestCase):
    def test_boottime_uses_tick_count_on_windows(self):
        import posture_worker as pw

        with mock.patch.object(pw.sys, "platform", "win32"), \
             mock.patch.object(pw, "_windows_tick_seconds", return_value=1234.5):
            self.assertEqual(pw.boottime(), 1234.5)

    def test_missing_deps_use_pip_names_off_linux(self):
        import posture_worker as pw

        real_import = __import__

        def no_cv2(name, *a, **kw):
            if name == "cv2":
                raise ImportError(name)
            return real_import(name, *a, **kw)

        with mock.patch("builtins.__import__", side_effect=no_cv2):
            with mock.patch.object(pw.sys, "platform", "win32"):
                self.assertIn("opencv-python-headless", pw.check_dependencies()[1])
            with mock.patch.object(pw.sys, "platform", "linux"):
                self.assertIn("python-opencv", pw.check_dependencies()[1])


if __name__ == "__main__":
    unittest.main()
