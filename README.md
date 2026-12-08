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

The example pre-transaction hook marks the existing boot deployment pending
before pacman changes Limine, mkinitcpio, or kernel build inputs. Its early
filename orders it ahead of the standard Limine removal and deployment hooks.
[Pending deployment hook](examples/05-cachyos-boot-deployment-pending.hook)

Enable it only with a compatible Limine/mkinitcpio deployment provider.
The provider's `/usr/bin/cachyos-boot-check begin` command must write the
pending record before returning success. If it fails, including when the
command is absent or incompatible, pacman aborts the matching transaction
before modifying packages. A successful rebuild is responsible for providing
completion evidence. The example is installed only when explicitly enabled.
