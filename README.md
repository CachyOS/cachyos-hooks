# cachyos-hooks

Pacman hooks for setting up system identification files and other features of CachyOS.

File name | Description
:--- | :---
cachyos-branding | Fixes files like `os-release`, `lsb-release`, `issues` for CachyOS.
cachyos-branding.hook | Runs `cachyos-branding` script after the `cachyos-hooks` package is updated.
cachyos-plymouth-initramfs.hook | Replaces plymouth script to update initrd with ``update-initramfs``
cachyos-reboot-required | Notifies user to reboot after essential system files have been updated.
cachyos-reboot-required.hook | Runs `cachyos-reboot-required` after any listed essential system files have been updated.
lsb-release.hook | Runs `cachyos-branding` script after package `lsb-release` has been updated.
os-release.hook | Runs `cachyos-branding` scirpt after package `filesystem` has been updated.
update-initramfs | Helper script for autodetecting and using installed initramfs generator
po/ | Translations of the `cachyos-reboot-required` notification (gettext domain `cachyos-reboot-required`).

Install the pending hook at `/etc/pacman.d/hooks/05-cachyos-boot-deployment-pending.hook`
to opt in to deployment tracking with a compatible provider. With tracking active,
the reboot hook checks changes to boot files and checks before recommending a reboot.
It calls `/usr/bin/cachyos-boot-check --protocol=1 --pacman-hook`.
A missing or inconclusive result produces a warning instead of a recommendation.

Run `bash tests/reboot-required.sh` to exercise terminal and desktop messages with
mock validation results and desktop sessions.
