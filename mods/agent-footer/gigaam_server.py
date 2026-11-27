"""Compatibility entry point for existing GigaAM callers."""
import runpy
import sys
from pathlib import Path

sys.argv[1:1] = ["--engine", "gigaam"]
runpy.run_path(str(Path(__file__).with_name("asr_server.py")), run_name="__main__")
