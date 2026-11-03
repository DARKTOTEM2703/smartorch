import tempfile
import unittest
from pathlib import Path

from smartorch.agent.loop import _claim_root, _release_root


class WorkspaceLockTests(unittest.TestCase):
    def test_only_one_run_per_workspace(self):
        root = Path(tempfile.mkdtemp(prefix="so-lock-"))
        self.assertTrue(_claim_root(root))
        self.assertFalse(_claim_root(root))
        _release_root(root)
        self.assertTrue(_claim_root(root))
        _release_root(root)

    def test_different_workspaces_do_not_block_each_other(self):
        a = Path(tempfile.mkdtemp(prefix="so-lock-a-"))
        b = Path(tempfile.mkdtemp(prefix="so-lock-b-"))
        self.assertTrue(_claim_root(a))
        self.assertTrue(_claim_root(b))
        _release_root(a)
        _release_root(b)


if __name__ == "__main__":
    unittest.main()
