"""Build the local dashboard before starting the single-process application."""
import shutil
import subprocess
import os
from pathlib import Path


def build_dashboard():
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise OSError("Node.js and npm are required to build the dashboard. Install Node.js 22.12+ first.")
    if not (frontend / "node_modules" / ".package-lock.json").exists():
        subprocess.run([npm, "ci"], cwd=frontend, check=True)
    subprocess.run([npm, "run", "build"], cwd=frontend, check=True)
