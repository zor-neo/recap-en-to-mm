from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RENDER_WORKER = PROJECT_ROOT / "app" / "render_worker.py"


class RenderWorkerImportPathTests(unittest.TestCase):
    def test_project_root_is_available_before_core_import(self):
        bootstrap_probe = r"""
import builtins
import importlib.util
import runpy
import sys

real_import = builtins.__import__

def intercept_core_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "core":
        spec = importlib.util.find_spec("services.text_overlay_service")
        if spec is None or not spec.origin:
            raise AssertionError("services.text_overlay_service is not importable")
        print(spec.origin)
        raise SystemExit(0)
    return real_import(name, globals, locals, fromlist, level)

builtins.__import__ = intercept_core_import
runpy.run_path(sys.argv[1], run_name="render_worker_bootstrap_test")
raise AssertionError("render worker did not reach its core import")
"""
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        result = subprocess.run(
            [sys.executable, "-I", "-c", bootstrap_probe, str(RENDER_WORKER)],
            cwd=Path(tempfile.gettempdir()),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        expected = str(PROJECT_ROOT / "services" / "text_overlay_service.py")
        self.assertEqual(Path(result.stdout.strip()).resolve(), Path(expected).resolve())


if __name__ == "__main__":
    unittest.main()
