"""The service runs on Python 3.11 (the Space's image): the code must compile there, whatever Python the tests run on.
A nested f-string quote that 3.12 accepts took the site down on 2027-01-01."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_app_compiles_on_the_services_python():
    py = shutil.which("python3.11")
    if not py:
        pytest.skip("no python3.11 here")
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([py, "-m", "compileall", "-q", "-f", str(root / "app")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
