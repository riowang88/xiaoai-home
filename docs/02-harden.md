# 2. Harden the speaker

The patched image keeps SSH on permanently with a published default password
(`open-xiaoai`), **and** the stock rootfs ships
`/etc/dropbear/authorized_keys` with a 4096-bit RSA key commented
`chen@beijing` (`SHA256:SAbchSGcIrjeHNsRxehXfCSMmQKc1A4vlrpSzqgDU80`).
Whoever holds that private key can log in as root on your LAN. `/etc` is
read-only squashfs, so the file is masked with a bind mount instead.

1. Log in once with the default password and change it: `passwd`.
2. Make a key the speaker understands. Its dropbear is 2017.75 built with
   **RSA only** — no ed25519, no ECDSA — and signs with `ssh-rsa` (SHA-1),
   which current OpenSSH refuses by default:

   ```sh
   ssh-keygen -t rsa -b 3072 -N "" -C xiaoai-lx06 -f ~/.ssh/xiaoai_lx06
   ```

   `~/.ssh/config`:

   ```
   Host xiaoai
       HostName <speaker-ip>
       User root
       IdentityFile ~/.ssh/xiaoai_lx06
       IdentitiesOnly yes
       HostKeyAlgorithms +ssh-rsa
       PubkeyAcceptedAlgorithms +ssh-rsa
   ```

3. Install the key and the boot script (asks for the new password once):

   ```sh
   ssh xiaoai 'mkdir -p /data/etc/dropbear && chmod 700 /data/etc/dropbear && cat > /data/etc/dropbear/authorized_keys && chmod 600 /data/etc/dropbear/authorized_keys' < ~/.ssh/xiaoai_lx06.pub
   scp -O speaker/init.sh xiaoai:/data/init.sh
   ```

4. Reboot and check: `ssh xiaoai 'mount | grep authorized; cut -c1-20 /etc/dropbear/authorized_keys'`
   must show the bind mount and your key.

Between boot and `rc.local` the factory key is briefly live; keep the speaker
on a LAN you trust.
