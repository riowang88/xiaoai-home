"""Stop the upstream server from opening the speaker's mic on connect.

Upstream's test() (run one second after every connection) starts recording
and playback streams for the bridge's own wake word and voice channel. The
stock assistant does our listening, so streaming the mic to the NAS would
only cost bandwidth. Fails the build if upstream changed.

Run from the root of an open-xiaoai checkout.
"""

import pathlib
import re
import sys

path = pathlib.Path("examples/xiaozhi/src/server.rs")
src = path.read_text(encoding="utf-8")

pattern = re.compile(
    r'(async fn test\(\) -> Result<\(\), AppError> \{\n'
    r'    SpeakerManager::play_text\("已连接"\)\.await\?;\n)'
    r'.*?'
    r'(\n    Ok\(\(\)\)\n\})',
    re.S,
)
new, count = pattern.subn(r"\1\2", src)
if count != 1:
    sys.exit(f"patch_server: test() not found as expected in {path}; upstream changed")
# AudioConfig and json! were only used by the removed calls.
new = new.replace("use open_xiaoai::services::audio::config::AudioConfig;\n", "")
path.write_text(new, encoding="utf-8")
print("patch_server: connect no longer starts mic/playback streams")
