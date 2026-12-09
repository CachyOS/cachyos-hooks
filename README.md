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
boot_deployment.py | Reference helper for checking fresh and retained kernel evidence in a verification provider.
examples/ | Opt-in hooks for provider integration.
tests/ | Unit tests for kernel evidence reconciliation.

## Opt-in Limine deployment tracking

The example pre-transaction hook marks the deployment pending for Limine's
mkinitcpio rebuild and deployment triggers and the additional paths listed in
the hook. Its filename orders it before the standard Limine removal and
deployment hooks. The provider is responsible for verifying the full set of
boot inputs, including changes made outside pacman.
[Pending deployment hook](examples/05-cachyos-boot-deployment-pending.hook)

The example is for provider integration. Use a Limine build with the
mkinitcpio completion interface and activate the components in this order.

1. Install a compatible provider of `/usr/bin/cachyos-boot-check`.
2. Install the pending hook in `/etc/pacman.d/hooks/`.
3. Enable the provider's `/usr/lib/limine/mkinitcpio-deployment` helper.

Verify a full rebuild before relying on reboot advice. Each advisory you use
must consult `/usr/bin/cachyos-boot-check`. Use a checker-aware
`cachyos-reboot-required` for the pacman notification and a checker-aware
`cachy-update` for the updater's reboot prompt.

The hook calls `/usr/bin/cachyos-boot-check begin` and passes matched pacman
targets on standard input. `begin` must drain the stream even if it discards
the targets. Before returning success, it must write the pending record and bind
the evidence to the active transaction. Pacman aborts a matching transaction
before changing packages if `begin` fails. An EFI-only update, kernel removal,
or configuration change without a verified rebuild can leave the deployment
pending until the provider verifies a full rebuild.

### Evidence for targeted kernel rebuilds

A kernel selected for rebuild needs fresh evidence from the current transaction,
including when pacman reinstalls the same version. The Limine completion helper
receives the hashes of the images Limine rebuilt. The provider uses the effective
transaction targets to decide which kernels needed fresh output. Without verified
targets, require fresh builds for all required kernels.

`boot_deployment.py` is reference code for provider developers. A provider
supplies the runtime executable and can use this helper to check whether the
evidence covers all required kernels. It must establish which transaction
ran and that the prior record was complete on the same root and boot
filesystems. For an untouched kernel, it must verify that the shared inputs,
per-kernel inputs, deployed files, and menu entry still match that record. It
must check the selected boot entry and that both the pending hook and
completion helper were active. If any evidence is missing, leave verification
pending.

For reuse, bind the recorded input inventory to the producer profile, deployment
generation, kernel release and image hashes. The inventory must cover the
effective configuration, the selected files, and discovery results such as an
optional file being absent. Revalidate these observations against the current
system before comparing digests. A changed shared observation can require a new
build for several kernels. An unverified observation leaves reuse pending.

Run the reconciliation tests with `python3 -B -m unittest discover -s tests`.

A checker-only update can proceed if the package owns no matched paths and
the transaction changes no tracked boot inputs. A bundled upgrade that changes
tracked files still runs the installed checker before package writes.

Disable the Limine completion helper before disabling the pending hook. Otherwise
the helper may stop an image build when it cannot find the pending record. To
disable a manually installed hook, rename it so the name no longer ends in
`.hook`. For a package-managed hook in `/usr/share/libalpm/hooks/`, mask it with
a same-name symlink to `/dev/null` in the administrator hook directory. Disable
both before removing the checker, switching bootloaders, or repairing a system
whose boot partition the checker cannot verify. When re-enabling the integration,
verify a full rebuild before relying on reboot advice.

With Snapper, this example sorts ahead of the snapshot and boot-lock wait
hooks. Leave the example inactive on that layout until the provider
integration establishes the correct snapshot and lock ordering.
