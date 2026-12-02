import os
import sys
import threading
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import posture_worker


class EmitterTests(unittest.TestCase):
    def test_put_never_blocks_and_drops_only_frames(self):
        gate = threading.Event()
        written = []

        def slow_write(line):
            gate.wait(5)          # simulate a shell that stopped reading
            written.append(line)

        em = posture_worker._Emitter(write_line=slow_write, max_pending_frames=2)
        em.put({"type": "status", "status": "running"})
        for i in range(50):       # must return immediately despite the stalled writer
            em.put({"type": "frame", "i": i})
        em.put({"type": "calibration_saved", "mode": "seated"})
        self.assertGreater(em.dropped_frames, 0)
        gate.set()
        em.drain(5)
        types = [line.split('"type":"')[1].split('"')[0] for line in written]
        self.assertIn("status", types)
        self.assertIn("calibration_saved", types)
        self.assertLessEqual(types.count("frame"), 3)  # at most one in-flight + max pending

    def test_drain_flushes_in_order(self):
        out = []
        em = posture_worker._Emitter(write_line=out.append)
        for i in range(5):
            em.put({"type": "status", "i": i})
        em.drain(5)
        import json
        self.assertEqual([json.loads(line)["i"] for line in out], [0, 1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
