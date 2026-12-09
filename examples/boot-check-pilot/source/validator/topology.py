"""Read-only discovery for the audited CachyOS Limine/mkinitcpio layout."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess
from typing import Callable


_EFI_VARS = "/sys/firmware/efi/efivars"
_EFI_GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
_BLI_VENDOR = "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
_ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
_EFI_BINARY = "EFI/limine/limine_x64.efi"
_LOADER_SOURCE = "/usr/share/limine/BOOTX64.EFI"
_HOOK = "/etc/pacman.d/hooks/90-mkinitcpio-install.hook"
_PENDING_HOOK = "05-cachyos-boot-deployment-pending.hook"
_PENDING_HOOK_HASH = "f7326c0ea63789ca56b78ccb2fe710ae8329f4ddeffa88d376224c4f9ad53dab"
_HOOK_HASHES = {
    "a0689d022b3b505d42098b528f59df43d5a7f51e32efcf91f98081e3bbbff00c",
    "40d686b1deafb284a91a0dccec239649a336bc4a9ab90e2f187ee194d64bb0fc",
}
_GUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_PACMAN = "/usr/bin/pacman"
_MOUNTS = ("/usr/bin/findmnt", "--kernel", "--list", "--json", "--output",
           "TARGET,SOURCE,FSTYPE,UUID,PARTUUID,FSROOT")
_DEVICES = ("/usr/bin/lsblk", "--list", "--json", "--output",
            "PATH,TYPE,UUID,PARTUUID,PARTTYPE")
Run = Callable[[tuple[str, ...]], str]


class TopologyUnknown(Exception):
    """The active layout cannot be established within the supported scope."""


class TopologyInvalid(Exception):
    """The supported layout has a definite boot deployment inconsistency."""


@dataclass(frozen=True)
class Artifact:
    path: Path
    blake2b: str | None


@dataclass(frozen=True)
class Entry:
    package: str
    kernel: Artifact
    initramfs: Artifact
    early_initrds: tuple[Artifact, ...]
    configuration_sha256: str = ""


@dataclass(frozen=True)
class Topology:
    config: Path
    config_blake2b: str
    boot: Path
    entries: tuple[Entry, ...]
    default_package: str
    boot_device: str
    boot_partition: str


def _run(argv: tuple[str, ...]) -> str:
    result = subprocess.run(
        argv, env={"PATH": "/usr/bin", "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
        capture_output=True, timeout=10, check=True,
    )
    return result.stdout.decode("utf-8")


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise TopologyUnknown("expected a regular file while resolving boot topology")
    with path.open("rb") as file:
        data = file.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise TopologyUnknown("boot topology file exceeds the supported size")
    return data


def _layers(root: Path) -> dict[str, str]:
    paths = []
    for name in ("usr/share/limine-entry-tool.d", "etc/limine-entry-tool.conf",
                 "etc/limine-entry-tool.d", "etc/default/limine"):
        path = root / name
        if path.is_symlink():
            raise TopologyUnknown("symlinked Limine tool settings are unsupported")
        if name.endswith(".d") and _present(path):
            paths.extend(sorted(path.glob("*.conf")))
        elif _present(path):
            paths.append(path)

    settings = {}
    for path in paths:
        for line in _read(path).decode("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            match = re.fullmatch(r"([A-Z][A-Z0-9_]*)(\[[^\[\]]+\])?\s*(\+?=)\s*(.*)", line)
            if not match:
                raise TopologyUnknown("unsupported Limine tool setting syntax")
            key, index, operator, value = match.groups()
            if key == "KERNEL_CMDLINE":
                continue  # The firmware config contains the effective kernel cmdline.
            if index or operator != "=" or "\x00" in value:
                raise TopologyUnknown("unsupported Limine tool setting syntax")
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            if any(char in value for char in '"`$\\'):
                raise TopologyUnknown("ambiguous Limine tool setting")
            settings[key] = value
    return settings


def _package_layout(root: Path, run: Run) -> bool:
    versions = run((_PACMAN, "-Q", "limine", "limine-mkinitcpio-hook", "mkinitcpio"))
    versions = dict(line.split() for line in versions.splitlines())
    if versions.get("limine") != "12.11.3-1" or versions.get("limine-mkinitcpio-hook") != "1.41.0-1":
        raise TopologyUnknown("Limine bootloader or package integration version is unaudited")
    if "mkinitcpio" not in versions:
        raise TopologyUnknown("the packaged mkinitcpio generator is required")
    if run(("/usr/bin/pacman-conf", "HookDir")).split() != ["/etc/pacman.d/hooks/"]:
        raise TopologyUnknown("custom ALPM hook directories are unsupported")
    hook_dir = root / "etc/pacman.d/hooks"
    overrides = {path.name for path in hook_dir.glob("*.hook")}
    if _PENDING_HOOK in overrides:
        if hashlib.sha256(_read(hook_dir / _PENDING_HOOK)).hexdigest() != _PENDING_HOOK_HASH:
            raise TopologyUnknown("the administrator pending hook differs from the audited example")
        overrides.remove(_PENDING_HOOK)
    if overrides != {Path(_HOOK).name}:
        raise TopologyUnknown("additional administrator ALPM hook overrides are unsupported")
    if hashlib.sha256(_read(root / _HOOK.lstrip("/"))).hexdigest() not in _HOOK_HASHES:
        raise TopologyUnknown("the effective mkinitcpio hook differs from the audited Limine hook")
    if run((_PACMAN, "-Qqo", _HOOK)).strip() != "limine-mkinitcpio-hook":
        raise TopologyUnknown("the effective mkinitcpio hook is not owned by Limine integration")
    if run((_PACMAN, "-Qqo", _LOADER_SOURCE)).strip() != "limine":
        raise TopologyUnknown("the Limine EFI image has unexpected package ownership")

    settings = _layers(root)
    if settings.get("ESP_PATH") not in ("/boot", "/boot/"):
        raise TopologyUnknown("the audited ESP layout requires ESP_PATH=/boot")
    if settings.get("BOOT_PATH", "") not in ("", "/boot", "/boot/"):
        raise TopologyUnknown("separate ESP and boot paths are unsupported")
    if settings.get("ENABLE_UKI", "no").lower() != "no":
        raise TopologyUnknown("UKI deployment is unsupported")
    if settings.get("ENABLE_ENROLL_LIMINE_CONFIG", "no").lower() not in ("", "no"):
        raise TopologyUnknown("EFI configuration checksum enrollment is unsupported")
    if settings.get("LIMINE_BINARY_PATH"):
        raise TopologyUnknown("a custom Limine EFI image is unsupported")
    verification = settings.get("ENABLE_VERIFICATION", "no").lower()
    if verification not in ("yes", "no"):
        raise TopologyUnknown("unsupported Limine file verification setting")
    return verification == "yes"


def _mount_at(mounts: list[dict], target: str) -> dict | None:
    matches = [mount for mount in mounts if mount["target"] == target]
    if len(matches) > 1:
        raise TopologyUnknown("multiple filesystems are stacked at a required mountpoint")
    return matches[0] if matches else None


def _boot_mount(root: Path, mounts: list[dict], devices: list[dict]) -> dict:
    fstab = _read(root / "etc/fstab").decode("utf-8")
    specs = [fields for line in fstab.splitlines()
             if not line.lstrip().startswith("#") and len(fields := line.split()) >= 4
             and fields[1] == "/boot"]
    if len(specs) != 1 or specs[0][2] != "vfat":
        raise TopologyUnknown("fstab does not identify one VFAT /boot filesystem")
    spec = re.fullmatch(r"(UUID|PARTUUID)=([0-9a-fA-F-]+)", specs[0][0])
    if not spec:
        raise TopologyUnknown("fstab must identify the ESP by UUID or PARTUUID")

    mount = _mount_at(mounts, "/boot")
    if mount is None:
        raise TopologyInvalid("the expected /boot filesystem is not mounted")
    if mount["fstype"] != "vfat" or mount["fsroot"] != "/":
        raise TopologyInvalid("/boot is not the expected VFAT partition")
    if any(item["target"].startswith("/boot/") for item in mounts):
        raise TopologyUnknown("a submount shadows part of the ESP")

    tag = spec[1].lower()
    identifier = mount[tag]
    if not identifier:
        raise TopologyUnknown("could not resolve the mounted ESP identifier")
    if spec[2].lower() != identifier.lower():
        raise TopologyInvalid("the mounted ESP does not match the fstab device")
    partition = mount["partuuid"]
    if not partition or not re.fullmatch(_GUID, partition):
        raise TopologyUnknown("the mounted ESP has no usable GPT partition identity")
    matching = [item for item in devices if (item["partuuid"] or "").lower() == partition.lower()]
    if len(matching) != 1 or matching[0]["path"] != mount["source"]:
        raise TopologyUnknown("the ESP partition identity is ambiguous")
    if matching[0]["type"] != "part" or (matching[0]["parttype"] or "").lower() != _ESP_TYPE:
        raise TopologyUnknown("/boot is not uniquely identified as a GPT ESP")
    return mount


def _smbios(root: Path) -> None:
    data = _read(root / "sys/firmware/dmi/tables/DMI")
    offset = 0
    while offset + 4 <= len(data):
        kind, length = data[offset:offset + 2]
        strings = offset + length
        end = data.find(b"\0\0", strings)
        if length < 4 or end == -1:
            break
        if kind == 11 and data[strings:end].startswith(b"limine:config:"):
            raise TopologyUnknown("SMBIOS overrides the ESP Limine configuration")
        if kind == 127:
            return
        offset = end + 2
    raise TopologyUnknown("could not verify SMBIOS configuration precedence")


def _firmware(root: Path, mounts: list[dict], partition: str, run: Run) -> bool:
    variables = _mount_at(mounts, _EFI_VARS)
    if variables is None or variables["fstype"] != "efivarfs":
        raise TopologyUnknown("UEFI firmware variables are unavailable")
    variables_path = root / _EFI_VARS.lstrip("/")
    secure_boot = variables_path / f"SecureBoot-{_EFI_GLOBAL}"
    if _present(secure_boot):
        data = _read(secure_boot)
        if len(data) != 5 or data[4] != 0:
            raise TopologyUnknown("Secure Boot is active or its state cannot be established")
    elif _present(variables_path / f"SetupMode-{_EFI_GLOBAL}"):
        raise TopologyUnknown("Secure Boot firmware variables are incomplete")
    # Firmware without Secure Boot support (including non-secure OVMF) has neither variable.
    _smbios(root)

    boot = run(("/usr/bin/efibootmgr", "-v"))
    current = re.findall(r"^BootCurrent:[ \t]*([0-9A-Fa-f]{4})[ \t]*$", boot, re.MULTILINE)
    order = re.findall(r"^BootOrder:[ \t]*([0-9A-Fa-f]{4})(?:,[0-9A-Fa-f]{4})*[ \t]*$",
                       boot, re.MULTILINE)
    if len(current) != 1 or current != order or re.search(r"^BootNext:", boot, re.MULTILINE):
        raise TopologyUnknown("UEFI default and next boot do not select the running loader")
    efipath = re.escape("\\" + _EFI_BINARY.replace("/", "\\"))
    entries = re.findall(
        rf"^Boot{current[0]}\*[ \t]+[^\r\n]+?[ \t]HD\([0-9]+,GPT,({_GUID}),"
        rf"0x[0-9a-f]+,0x[0-9a-f]+\)/(?:{efipath}|File\({efipath}\))[ \t]*$",
        boot, re.MULTILINE | re.IGNORECASE,
    )
    if len(entries) != 1:
        raise TopologyUnknown("the configured firmware loader is outside the audited Limine layout")
    if entries[0].lower() != partition.lower():
        raise TopologyInvalid("firmware selects a different partition than the mounted ESP")

    if _present(variables_path / f"LoaderEntryOneShot-{_BLI_VENDOR}"):
        raise TopologyUnknown("a one-shot Limine menu selection is pending")
    return _present(variables_path / f"LoaderEntryDefault-{_BLI_VENDOR}")


def _fat_path(base: Path, relative: str) -> Path | None:
    path = base
    for component in relative.split("/"):
        matches = [child for child in path.iterdir() if child.name.lower() == component.lower()]
        if not matches:
            return None
        if len(matches) != 1 or matches[0].is_symlink():
            raise TopologyUnknown("ambiguous or symlinked file on the ESP")
        path = matches[0]
    return path


def _config(root: Path, boot: Path) -> Path:
    binary = _fat_path(boot, _EFI_BINARY)
    if binary is None:
        raise TopologyInvalid("the selected Limine EFI image is missing")
    if _read(binary) != _read(root / _LOADER_SOURCE.lstrip("/")):
        raise TopologyUnknown("the selected EFI image differs from the packaged Limine image")
    for earlier in ("EFI/limine/limine.conf", "EFI/BOOT/limine.conf",
                    "boot/limine/limine.conf", "boot/limine.conf", "limine/limine.conf"):
        if _fat_path(boot, earlier) is not None:
            raise TopologyUnknown("an alternate ESP configuration can take precedence")
    config = _fat_path(boot, "limine.conf")
    if config is None:
        raise TopologyInvalid("the managed Limine configuration is missing from the ESP")
    return config


def _sections(config: bytes) -> dict[tuple[str, ...], dict[str, list[str]]]:
    title = ()
    sections = {title: {}}
    for line in config.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "${" in line or any(ord(char) < 32 and char != "\t" for char in line):
            raise TopologyUnknown("Limine macros or control characters are unsupported")
        if match := re.fullmatch(r"(/+)\+?([^/\\#]+)", line):
            level, name = len(match[1]), match[2]
            if level > len(title) + 1 or name != name.strip() or len(name.encode()) > 255:
                raise TopologyUnknown("unsupported Limine entry hierarchy or name")
            title = title[:level - 1] + (name,)
            if title in sections:
                raise TopologyUnknown("duplicate Limine menu entry name")
            sections[title] = {}
        elif match := re.fullmatch(r"([a-zA-Z0-9_]+):[ \t]*(.{0,4095})", line):
            sections[title].setdefault(match[1].lower(), []).append(match[2])
        else:
            raise TopologyUnknown("unsupported Limine configuration syntax")
    return sections


def _marker(options: dict[str, list[str]], key: str) -> str | None:
    values = [word[len(key) + 1:] for comment in options.get("comment", [])
              for word in comment.split() if word.startswith(f"{key}=")]
    if len(values) > 1:
        raise TopologyUnknown("ambiguous Limine entry ownership")
    return values[0] if values else None


def _entry_root(cmdline: str, root_mount: dict, devices: list[dict]) -> None:
    if any(char in cmdline for char in '\\"\''):
        raise TopologyUnknown("quoted kernel command lines are outside the audited layout")
    arguments = cmdline.split()
    roots = [item[5:] for item in arguments if item.startswith("root=")]
    root_uuid = root_mount["uuid"]
    if not root_uuid or len(roots) != 1 or roots[0].lower() != f"uuid={root_uuid.lower()}":
        raise TopologyUnknown("the boot entry root cannot be matched to the mounted root")
    root_devices = [item for item in devices if (item["uuid"] or "").lower() == root_uuid.lower()]
    source = root_mount["source"].partition("[")[0]
    if len(root_devices) != 1 or root_devices[0]["type"] != "part" or root_devices[0]["path"] != source:
        raise TopologyUnknown("the root filesystem device is ambiguous or unsupported")
    fsroot = root_mount["fsroot"]
    rootflags = [item[10:] for item in arguments if item.startswith("rootflags=")]
    if len(rootflags) > 1:
        raise TopologyUnknown("multiple kernel rootflags are unsupported")
    flags = rootflags[0].split(",") if rootflags else []
    filesystem = root_mount["fstype"]
    fstypes = [item[11:] for item in arguments if item.startswith("rootfstype=")]
    if fstypes and fstypes != [filesystem]:
        raise TopologyUnknown("the boot entry specifies a different root filesystem type")
    if filesystem == "btrfs":
        subvolumes = ["/" + flag[7:].lstrip("/") for flag in flags if flag.startswith("subvol=")]
        if (subvolumes != [fsroot] or any(flag.startswith("subvolid=") for flag in flags)
                or "/.snapshots/" in fsroot):
            raise TopologyUnknown("the boot entry does not identify the active nonsnapshot root subvolume")
    elif filesystem != "ext4" or fsroot != "/" or any(flag.startswith("subvol") for flag in flags):
        raise TopologyUnknown("root filesystem topology is outside the audited layout")


def _artifact(boot: Path, value: str, expected: str, hashes: bool) -> Artifact:
    reference = re.fullmatch(r"boot\(\):/([a-zA-Z0-9._+/-]+)(?:#([0-9a-fA-F]{128}))?", value)
    if not reference:
        raise TopologyUnknown("Limine artifact reference syntax is outside the audited layout")
    if reference[1].lower() != expected.lower():
        raise TopologyInvalid("a managed boot entry references the wrong artifact path")
    if hashes and not reference[2]:
        raise TopologyInvalid("a managed boot entry lacks its configured verification hash")
    return Artifact(boot / reference[1], reference[2].lower() if reference[2] else None)


def _entries(config: bytes, boot: Path, machine: str, root_mount: dict,
             devices: list[dict], hashes: bool, firmware_default: bool) -> tuple[tuple[Entry, ...], str]:
    sections = _sections(config)
    options = sections[()]
    if options.get("remember_last_entry", ["no"]) != ["no"] or "global_dtb" in options:
        raise TopologyUnknown("remembered selection or a global device tree is unsupported")
    owners = [title for title, fields in sections.items()
              if len(title) == 1 and _marker(fields, "machine-id") == machine]
    if len(owners) != 1 or set(sections[owners[0]]) - {"comment"}:
        raise TopologyUnknown("the current root does not identify a unique managed Limine directory")
    owner = owners[0]
    default = options.get("default_entry", [])
    if len(default) != 1:
        if firmware_default:
            raise TopologyUnknown("a persistent firmware menu selection can override the Limine default")
        raise TopologyUnknown("an explicit, unique Limine default path is required")

    entries = {}
    for title, fields in sections.items():
        if len(title) != 2 or title[:1] != owner:
            continue
        package = _marker(fields, "kernel-id")
        if package is None or package.endswith("-fallback"):
            continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9._+-]*", package) or package in entries:
            raise TopologyUnknown("ambiguous managed kernel ID in Limine config")
        if fields.get("protocol") != ["linux"] or set(fields) - {
            "comment", "protocol", "path", "module_path", "cmdline",
        }:
            raise TopologyUnknown("managed entry uses an unsupported Linux boot option")
        if any(other[:2] == title and len(other) > 2 for other in sections):
            raise TopologyUnknown("a managed kernel is a Limine submenu")
        paths = fields.get("path", [])
        modules = fields.get("module_path", [])
        cmdline = fields.get("cmdline", [])
        if len(paths) != 1 or not modules or len(cmdline) != 1:
            raise TopologyInvalid("a managed kernel entry is missing an unambiguous required directive")
        _entry_root(cmdline[0], root_mount, devices)
        prefix = f"{machine}/{package}"
        microcode = ()
        if len(modules) == 2:
            name = modules[0].partition("#")[0].removeprefix("boot():/")
            if name not in {"amd-ucode.img", "intel-ucode.img"}:
                raise TopologyUnknown("managed entry has an unsupported early initrd")
            microcode = (_artifact(boot, modules[0], name, hashes),)
        elif len(modules) != 1:
            raise TopologyUnknown("managed entry has multiple unsupported early initrds")
        payload = json.dumps([title, fields], sort_keys=True, separators=(",", ":"))
        entries[package] = (title, Entry(
            package, _artifact(boot, paths[0], f"{prefix}/vmlinuz", hashes),
            _artifact(boot, modules[-1], f"{prefix}/initramfs", hashes), microcode,
            hashlib.sha256(payload.encode()).hexdigest(),
        ))

    selected = [entry.package for title, entry in entries.values() if "/".join(title) == default[0]]
    if len(selected) != 1:
        raise TopologyUnknown("the Limine default is outside the verified current-root entries")
    return tuple(entry for _, entry in entries.values()), selected[0]


def discover_topology(*, root: Path = Path("/"), run: Run = _run) -> Topology:
    """Discover the active boot entries using reads and read-only system queries."""
    try:
        hashes = _package_layout(root, run)
        mounts = json.loads(run(_MOUNTS))["filesystems"]
        devices = json.loads(run(_DEVICES))["blockdevices"]
        boot_mount = _boot_mount(root, mounts, devices)
        root_mount = _mount_at(mounts, "/")
        if root_mount is None:
            raise TopologyUnknown("the current root filesystem is unavailable")
        partition = boot_mount["partuuid"].lower()
        firmware_default = _firmware(root, mounts, partition, run)
        boot = root / "boot"
        config = _config(root, boot)
        machine = _read(root / "etc/machine-id").decode("ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{32}", machine):
            raise TopologyUnknown("the current root has no usable machine ID")
        contents = _read(config)
        entries, selected = _entries(contents, boot, machine, root_mount, devices, hashes, firmware_default)
        return Topology(config, hashlib.blake2b(contents).hexdigest(), boot, entries,
                        selected, boot_mount["source"], partition)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as err:
        raise TopologyUnknown("could not obtain reliable evidence for the Limine topology") from err
