import csv
import io
import shutil
import tempfile
import unittest
from pathlib import Path
import progress as p


class ProgressTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("board.csv", "tasks.json"):
            shutil.copy(p.ROOT / name, self.root / name)
        self.proof = dict(owner="agent", reviewer="review", revision="123", evidence="tests")

    def test_approval(self):
        for k, s, args in [
            ("G02", "ACTIVE", self.proof), ("G01", "BLOCKED", {}),
            ("G01", "DONE", {}), ("G01", "DONE", dict(self.proof, reviewer="agent"))]:
            with self.assertRaises(ValueError):
                p.update(self.root, k, s, args)
        p.update(self.root, "G01", "ACTIVE", {"owner": "agent"})
        p.update(self.root, "G01", "REVIEW", {"revision": "123", "evidence": "tests"})
        p.update(self.root, "G01", "DONE", {"reviewer": "review"})
        for key in ("G02", "G03"):
            p.update(self.root, key, "DONE", self.proof)
        rows = list(csv.DictReader(io.StringIO(p.csv_text(p.snapshot(self.root))), delimiter=";"))
        self.assertEqual(len(rows), 81)
        self.assertEqual(sum(r["depends_on"] == "G03" for r in rows), 21)
        for k in ("B01", "H01"):
            p.update(self.root, k, "ACTIVE", {"owner": k})
        self.assertEqual(sum(r["status"] == "ACTIVE" for r in p.snapshot(self.root)), 2)
        with self.assertRaises(ValueError):
            p.update(self.root, "G01", "TODO", {})

    def test_stand(self):
        all_done = {r["id"]: dict(self.proof, status="DONE") for r in p.snapshot(self.root)}
        for k in ("W03", "W04"):
            with self.assertRaisesRegex(ValueError, k):
                p.snapshot(self.root, all_done)
            all_done[k]["permit_ref"] = "stand/permit/" + k
        self.assertEqual(len(p.snapshot(self.root, all_done)), 81)

