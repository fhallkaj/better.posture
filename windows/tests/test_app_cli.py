import unittest
from unittest import mock

import _util  # noqa: F401

from better_posture_win import app


class ArgvTests(unittest.TestCase):
    def test_bare_launch_starts_gui(self):
        with mock.patch.object(app, "run_gui", return_value=0) as gui:
            self.assertEqual(app.main([]), 0)
        gui.assert_called_once()

    def test_unknown_option_never_starts_gui(self):
        with mock.patch.object(app, "run_gui") as gui, mock.patch("builtins.print"):
            self.assertEqual(app.main(["--status"]), 2)
        gui.assert_not_called()

    def test_commands_go_to_the_running_app(self):
        with mock.patch.object(app, "run_client", return_value=0) as client, mock.patch.object(app, "run_gui") as gui:
            app.main(["status"])
        client.assert_called_once_with(["status"])
        gui.assert_not_called()

    def test_wrong_argument_counts_are_rejected_before_dispatch(self):
        for argv in (["quit", "--help"], ["snooze", "1", "hour"], ["mode"], ["status", "x"]):
            with mock.patch("builtins.print"), mock.patch.object(app, "_ensure_cli_stdout"):
                self.assertEqual(app.run_client(argv), 2, argv)

    def test_worker_mode(self):
        with mock.patch.object(app, "run_worker", return_value=0) as worker:
            app.main(["--worker", "--model", "m.onnx"])
        worker.assert_called_once_with(["--model", "m.onnx"])


if __name__ == "__main__":
    unittest.main()
