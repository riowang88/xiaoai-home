import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "assistant"))

# The Rust module only exists inside the image; app.py is not imported by tests.
sys.modules.setdefault("open_xiaoai_server", types.ModuleType("open_xiaoai_server"))
