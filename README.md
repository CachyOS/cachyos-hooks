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

## Opt-in Limine deployment tracking

The example pre-transaction hook marks the deployment pending for Limine's
mkinitcpio rebuild and deployment triggers and the additional paths listed in
the hook. Its filename orders it before the standard Limine removal and
deployment hooks. The provider is responsible for verifying the full set of
boot inputs, including changes made outside pacman.
[Pending deployment hook](examples/05-cachyos-boot-deployment-pending.hook)

The package leaves this example inactive. Enable it only when a compatible
provider supports this hook and its installation directory. The tested
location is `/usr/share/libalpm/hooks/05-cachyos-boot-deployment-pending.hook`.
The provider's `/usr/bin/cachyos-boot-check begin` command must write the
pending record before returning success. Pacman aborts a matching transaction
before changing packages if that command fails. An EFI-only update, kernel
removal, or configuration change without a verified rebuild can leave the
deployment pending until the provider verifies a full rebuild.

To disable the hook, rename the active file so its name no longer ends in
`.hook`. This also applies when switching bootloaders or before a chroot
repair that cannot verify the boot partition. Re-enable the hook once the
provider can inspect the supported installation again. Have it verify a
full rebuild before relying on reboot advice after repair.
