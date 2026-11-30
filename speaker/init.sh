#!/bin/sh
# /data/init.sh on a speaker flashed with the open-xiaoai patch.
# rc.local runs it in the background at every boot.
#
# 1. Replace the factory root key. The stock rootfs ships
#    /etc/dropbear/authorized_keys with a key nobody here owns, and the patch
#    turns dropbear on permanently, so bind our own file over it.
# 2. Start the open-xiaoai client against the bridge on the NAS.
#    Upstream's boot.sh waits until it can ping baidu.com, which never happens
#    once the speaker's internet access is blocked; wait for the bridge host.

KEYS=/data/etc/dropbear/authorized_keys
[ -s "$KEYS" ] && mount --bind "$KEYS" /etc/dropbear/authorized_keys

WORK_DIR=/data/open-xiaoai
CLIENT_BIN="$WORK_DIR/client"
SERVER_ADDRESS=$(cat "$WORK_DIR/server.txt" 2>/dev/null)

[ -x "$CLIENT_BIN" ] || exit 0
[ -n "$SERVER_ADDRESS" ] || exit 0

# ws://host:port -> host
HOST=${SERVER_ADDRESS#*://}
HOST=${HOST%%[:/]*}
while ! ping -c 1 -W 1 "$HOST" >/dev/null 2>&1; do
    sleep 2
done

kill -9 $(ps | grep "open-xiaoai/client" | grep -v grep | awk '{print $1}') >/dev/null 2>&1

# The client reconnects by itself; this loop only covers a crash.
while true; do
    "$CLIENT_BIN" "$SERVER_ADDRESS" >/dev/null 2>&1
    sleep 3
done
