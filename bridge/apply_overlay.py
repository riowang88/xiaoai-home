"""Hook control.py into the upstream bridge. Fails the build if upstream moved.

Run from the root of an open-xiaoai checkout.
"""

import pathlib
import sys

target = pathlib.Path("examples/xiaozhi/xiaozhi/xiaozhi.py")
src = target.read_text(encoding="utf-8")

anchor = "        asyncio.run_coroutine_threadsafe(XiaoAI.init_xiaoai(), self.loop)\n"
hook = (
    anchor
    + "        from xiaozhi.services.control import start_control_server\n"
    + "        asyncio.run_coroutine_threadsafe(start_control_server(), self.loop)\n"
)

if src.count(anchor) != 1:
    sys.exit(f"apply_overlay: anchor not found exactly once in {target}; upstream changed")
target.write_text(src.replace(anchor, hook), encoding="utf-8")
print("apply_overlay: control server hooked into XiaoZhi.run()")
