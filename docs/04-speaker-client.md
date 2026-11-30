# 4. Point the speaker at the bridge

The client binary comes from CI (`client-armv7` artifact of `publish.yml`),
built from the same pinned open-xiaoai commit as the bridge — not downloaded
from a release page at boot.

```sh
ssh xiaoai 'mkdir -p /data/open-xiaoai'
ssh xiaoai 'cat > /data/open-xiaoai/client && chmod +x /data/open-xiaoai/client' < client
echo 'ws://<NAS_IP>:4399' | ssh xiaoai 'cat > /data/open-xiaoai/server.txt'
ssh xiaoai reboot
```

`init.sh` waits until it can ping the bridge host (upstream waited for
baidu.com, which never answers once the speaker's internet is blocked), then
keeps the client running.

## Cutting Xiaomi off

Once everything works, block the speaker's internet access on the router.
The stock assistant ("小爱同学", music, alarms) stops working; the wake word
configured in `WAKE_WORDS` keeps working.
