# Packaged boot checker pilot

This draft exercises installation, activation, upgrade and removal of the
boot checker on the pinned disposable CachyOS VM. It builds on [#28][checker]
and uses the staged Limine completion writer from [!72][limine]. The test VM
uses UEFI, an ext4 root, one FAT ESP at `/boot` and standard and LTS CachyOS
kernels. The [pilot documentation](source/README.md) describes activation
and deactivation inside that guest.

Build the reviewed source as a regular user with the dependencies listed in
the [PKGBUILD](PKGBUILD). The builder uses GNU tar and gzip to assemble the
source archive, then runs makepkg with package checks enabled.

```sh
examples/boot-check-pilot/build /path/to/output
```

The recipe verifies the pinned SHA-256 of the source archive. The binary
package's build metadata describes the local build environment. The package
checks run 19 reconciliation tests and 31 validator and provider tests.

## Disposable VM evidence

The VM installed the actual pacman archives with its signature policy in force,
checked package ownership and integrity, and used the guarded activation
command. The VM used two package releases with identical runtime contents to
exercise a version change. Limine and the advisory consumers were staged
from the development branches. The updater's elevation was mocked.

- Installation preserved all boot files and left the integration inactive.
- With the integration active, the package-only release bump left the boot
  files and receipt bytes unchanged. The checker required verification again
  because that profile includes package versions in the build inputs.
- Upgrading LTS rebuilt only LTS, preserved the standard boot files and gave
  the usual reboot advice through both consumers.
- An omitted same-version rebuild, changed shared inputs, unreadable inputs,
  an older Limine writer, and a bundled pilot and kernel change each withheld
  reboot advice. Full rebuilds restored verification.
- With the marker missing, LTS still rebuilt and verification was withheld.
  After the reinstall, restoring the marker still left the old receipt
  unverified.
- Deactivation and package removal preserved both boot images and receipts.
  The guest then booted `6.18.67-1-cachyos-lts`, matched both deployed kernel
  binaries against their installed copies and reported zero failed units.

All 18 VM cases passed. The pilot requires the verified guest profile. Stock
rollout needs reliable evidence of the inputs actually used by mkinitcpio and
its hooks, as well as production package and privilege integration.

[checker]: https://github.com/CachyOS/cachyos-hooks/pull/28
[limine]: https://gitlab.com/Zesko/limine-entry-tool/-/merge_requests/72
