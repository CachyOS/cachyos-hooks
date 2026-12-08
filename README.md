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
provider supports this hook and its installation directory. For a manual
opt-in, use the administrator hook directory, normally `/etc/pacman.d/hooks/`.
The VM test used a staged copy in `/usr/share/libalpm/hooks/` and covered a
guest without Snapper.

The provider's `/usr/bin/cachyos-boot-check begin` command must write the
pending record before returning success. Pacman aborts a matching transaction
before changing packages if that command fails. An EFI-only update, kernel
removal, or configuration change without a verified rebuild can leave the
deployment pending until the provider verifies a full rebuild.

A checker-only update can proceed if the package owns no matched paths and
the transaction changes no tracked boot inputs. A bundled upgrade that changes
tracked files still runs the installed checker before package writes.

To disable a manually installed hook, rename the file so its name no longer
ends in `.hook`. For a package-managed hook in `/usr/share/libalpm/hooks/`,
mask it with a same-name symlink to `/dev/null` in the administrator hook
directory. Disable the hook before removing its provider, switching
bootloaders, or attempting a chroot repair that cannot verify the boot
partition. Re-enable it once the provider can inspect the supported
installation, and verify a full rebuild before relying on reboot advice.

With Snapper, the marker's current filename sorts ahead of the snapshot and
boot-lock wait hooks. Validate the ordering and lock wait policy for that
layout before enabling this example there.
