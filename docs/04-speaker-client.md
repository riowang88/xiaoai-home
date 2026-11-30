# 4. Point the speaker at the assistant

The client binary comes from CI (`client-armv7` artifact of `publish.yml`),
built from the same pinned open-xiaoai commit as the image — not downloaded
from a release page at boot.

```sh
ssh xiaoai 'mkdir -p /data/open-xiaoai'
ssh xiaoai 'cat > /data/open-xiaoai/client && chmod +x /data/open-xiaoai/client' < client
echo 'ws://<NAS_IP>:4399' | ssh xiaoai 'cat > /data/open-xiaoai/server.txt'
ssh xiaoai reboot
```

`init.sh` waits until it can ping the NAS (upstream waited for baidu.com),
then keeps the client running.

The speaker must stay online: its speech-to-text and text-to-speech are
Xiaomi's cloud services. Do not block its internet access.
