# CachyOS boot checker pilot

Use this package only in the pinned disposable UEFI Limine guest. The checker
verifies the guest identity and its ext4 root and FAT ESP before activation or
reading or writing deployment records. It expects the two audited kernel
packages and the Limine completion installer from draft MR !72.

The package installs the command, its private Python modules and the data used
to enable the pilot. In the guest, run `cachyos-boot-check pilot-enable` as root
between package transactions and rebuilds. It checks the Limine installer and
places the pending hook before enabling the completion helper. Start with a
full `limine-mkinitcpio` rebuild to establish a verified record.

Run `cachyos-boot-check pilot-disable` before removing the package. It removes
the helper, then the hook. Deployment records stay on the root filesystem and
ESP. To refresh the integration files for a different pilot payload, disable
the previous integration before upgrading, then enable the new integration
and verify a full rebuild. Even a package release bump changes the pilot's
verification inputs and leaves the previous record unverified. A missing or
changed integration file also leaves verification unverified while the Limine
installer can still build images.

The runner exercises installation, activation, an unchanged-payload release
bump, a new rebuild and deactivation before package removal. A stock-system
provider needs a verified inventory for its effective mkinitcpio hooks and
configuration, a supported production layout, packaged consumers and a privilege
policy for the unprivileged updater. The installed pilot reports `unknown`
outside the supported guest.
