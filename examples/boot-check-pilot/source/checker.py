#!/usr/bin/python3 -IB
"""Track a real ALPM rebuild in the pinned, disposable Limine VM."""

from dataclasses import asdict
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import uuid


PILOT_LIBRARY = Path("/usr/lib/cachyos-boot-check-pilot")
module_dir = (PILOT_LIBRARY if Path(__file__).resolve().parent == PILOT_LIBRARY
              else Path("/usr/local/lib/boot-integrity-test/python"))
sys.path.insert(0, str(module_dir))
from validator.artifacts import InvalidArtifacts, UnknownArtifacts, digest, package_kernels, run
from validator.check import BOOT_PARTITION_LOCK, check_inherited_boot_lock, inspect_deployment
from validator.topology import TopologyInvalid, TopologyUnknown
from validator.transaction import _parent_and_start, current_alpm_transaction


BOOT = Path("/boot")
DB_LOCK = Path("/var/lib/pacman/db.lck")
RUNTIME = Path("/run/boot-integrity-freshness")
TICKET = RUNTIME / "ticket.json"
STAGED = RUNTIME / "staged.json"
PREPARED = RUNTIME / "prepared.json"
ROOT_RECORD = Path("/var/lib/limine/boot-deployment-v1.json")
PACKAGES = {"linux-cachyos", "linux-cachyos-lts"}
MANIFEST_HEADER = "limine-mkinitcpio-deployment-v1"
RECORD_LIMIT = 16384
TARGET_LIMIT = 8192
PILOT_INSTALLER = Path("/usr/share/libalpm/scripts/limine-mkinitcpio-install")
PILOT_INSTALLER_HASH = "9b66331315a73a0eaeb81c5e1f3c62ca3cd8150ac8e3c12cd3dc16431ea53206"
PILOT_HOOK = Path("/etc/pacman.d/hooks/05-cachyos-boot-deployment-pending.hook")
PILOT_HELPER = Path("/usr/lib/limine/mkinitcpio-deployment")
REUSE = (Path(sys.path[0]) / "boot_deployment.py").is_file()
PRODUCER = "boot-integrity-vm-mkinitcpio-v1"
if REUSE:
    from boot_deployment import KernelEvidence, UnverifiedDeployment, reused_kernels
    from validator.checker_inputs import fingerprints

    PRODUCER = "boot-integrity-vm-mkinitcpio-reuse-v1"


def command(*args):
    result = run(*args)
    result.check_returncode()
    return result.stdout.strip()


def require_guest():
    if (os.geteuid() or Path("/sys/class/dmi/id/product_serial").read_text().strip()
            != "BOOT-INTEGRITY-VM" or Path("/sys/block/vda/serial").read_text().strip()
            != "BOOT-INTEGRITY-DISK"):
        raise UnknownArtifacts("Freshness prototype requires the disposable guest.")
    for mount, expected in (("/", "/dev/vda2 ext4"), ("/boot", "/dev/vda1 vfat")):
        if command("/usr/bin/findmnt", "-nro", "SOURCE,FSTYPE", "-M", mount) != expected:
            raise UnknownArtifacts("The guest root or ESP does not match the test layout.")


def identities():
    root = command("/usr/bin/findmnt", "-nro", "UUID", "-M", "/")
    esp = command("/usr/bin/findmnt", "-nro", "UUID,PARTUUID", "-M", "/boot").split()
    if not root or len(esp) != 2:
        raise UnknownArtifacts("Could not identify the guest root and ESP.")
    return {"root_fs_uuid": root.lower(), "root_subvol_uuid": None,
            "esp_fs_uuid": esp[0].lower(), "esp_partuuid": esp[1].lower()}


def esp_record():
    machine_id = Path("/etc/machine-id").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{32}", machine_id):
        raise UnknownArtifacts("Malformed guest machine ID.")
    return BOOT / machine_id / ".boot-deployment-v1.json"


def encode(record):
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()


def read_record(path):
    if path.resolve(strict=True) != path:
        raise UnknownArtifacts("Guest deployment record is symlinked.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        status = os.fstat(fd)
        if not stat.S_ISREG(status.st_mode) or status.st_uid != 0 or status.st_mode & 0o022:
            raise UnknownArtifacts("Guest deployment record has unexpected ownership or type.")
        data = stream.read(RECORD_LIMIT + 1)
    value = json.loads(data)
    if len(data) > RECORD_LIMIT or not isinstance(value, dict) or encode(value) != data:
        raise UnknownArtifacts("Guest deployment record is malformed.")
    return value, data


def write_record(path, value):
    if path.parent.resolve(strict=True) != path.parent:
        raise UnknownArtifacts("Guest deployment directory is symlinked.")
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encode(value))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        os.fsync(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        os.close(directory)


def transaction_identity(transaction=None):
    if transaction is None:
        transaction = current_alpm_transaction(DB_LOCK)
    if transaction is None:
        raise UnknownArtifacts("Could not identify the pacman process holding this transaction.")
    return asdict(transaction)


def mark_pending(source):
    generation = uuid.uuid4().hex
    pending = {"schema": 1, "generation": generation, "state": "pending"}
    ROOT_RECORD.parent.mkdir(mode=0o700, exist_ok=True)
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    write_record(ROOT_RECORD, pending | {"source": source} | identities())
    write_record(esp_record(), pending)
    return generation


def read_targets(stream):
    payload = stream.read(TARGET_LIMIT + 1)
    if len(payload) > TARGET_LIMIT:
        while stream.read(65536):
            pass
        return None
    if not payload.endswith(b"\n"):
        return None
    try:
        targets = payload[:-1].decode("ascii").split("\n")
    except UnicodeDecodeError:
        return None
    return targets if all(targets) else None


def previous_completion():
    try:
        record, data = read_record(ROOT_RECORD)
        side, _ = read_record(esp_record())
        generation = record.get("generation", "")
        if (record.get("schema") != 1 or record.get("producer") != PRODUCER
                or record.get("state") != "complete"
                or record.get("source") not in ("alpm", "manual")
                or not re.fullmatch(r"[0-9a-f]{64}", record.get("shared_inputs_sha256", ""))
                or not re.fullmatch(r"[0-9a-f]{32}", generation)
                or any(record.get(name) != value for name, value in identities().items())
                or side != sidecar(data, generation)):
            return None
        kernel_evidence(record)
        return record
    except (OSError, UnknownArtifacts, ValueError, KeyError, TypeError):
        # A damaged or absent prior record never prevents a new full deployment.
        return None


def deployment_ticket(generation, transaction, targets, previous):
    base = {"generation": generation, "transaction": transaction}
    ticket = base | {"targets": targets, "previous": previous}
    return ticket if len(encode(ticket)) <= RECORD_LIMIT else base


def begin():
    # ALPM closes stdin when the hook has no targets. Consume it through EOF
    # even when this provider only supports a full-set verification.
    captured_targets = read_targets(sys.stdin.buffer)
    transaction = transaction_identity()
    targets = captured_targets if REUSE else None
    with BOOT_PARTITION_LOCK.open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = previous_completion() if targets else None
        generation = mark_pending("alpm")
        write_record(STAGED, {"generation": generation, "images": {}})
        write_record(TICKET, deployment_ticket(generation, transaction, targets, previous))
    print("VM freshness: marked ALPM deployment pending")


def active_ticket(transaction=None):
    ticket, _ = read_record(TICKET)
    if ticket.get("transaction") != transaction_identity(transaction):
        raise UnknownArtifacts("The rebuild belongs to a different pacman transaction.")
    return ticket


def built(release, image):
    ticket = active_ticket()
    staged, _ = read_record(STAGED)
    if staged.get("generation") != ticket["generation"] or release in staged["images"]:
        raise UnknownArtifacts("The staging record is stale or repeats a kernel.")
    staged["images"][release] = digest(Path(image), release)
    write_record(STAGED, staged)


def input_digest(versions):
    # The guest has a fixed generator profile. Track its package versions and
    # configuration inputs. A general CachyOS input inventory is separate work.
    config = [Path("/etc/mkinitcpio.conf"), Path("/etc/default/limine"),
              *sorted(Path("/etc/mkinitcpio.conf.d").glob("*.conf"))]
    inputs = {"packages": versions, "generator_config": {
        str(path): digest(path, "mkinitcpio configuration") for path in config
    }}
    return hashlib.sha256(encode(inputs)).hexdigest()


def build_inputs(versions, releases):
    inputs = {"inputs_sha256": input_digest(versions)}
    if REUSE:
        packages = dict(line.split() for line in versions.splitlines())
        shared, per_kernel = fingerprints(packages, releases)
        if module_dir == PILOT_LIBRARY:
            # A same-version reinstall rewrites the local package record even
            # if all package and published image bytes are identical.
            for package, checksum in per_kernel.items():
                record = DB_LOCK.parent / "local" / f"{package}-{packages[package]}" / "desc"
                status = record.stat(follow_symlinks=False)
                if (record.resolve(strict=True) != record or not stat.S_ISREG(status.st_mode)
                        or status.st_uid != 0 or status.st_mode & 0o022):
                    raise UnknownArtifacts("Installed kernel package metadata is unverified.")
                per_kernel[package] = hashlib.sha256(
                    encode([checksum, status.st_ino, status.st_ctime_ns])
                ).hexdigest()
        inputs |= {"shared_inputs_sha256": shared, "kernel_inputs_sha256": per_kernel}
    return inputs


def snapshot(topology, kernels, *, source="alpm", versions=None, inputs=None):
    if versions is None:
        versions = command("/usr/bin/pacman", "-Q")
    packages = dict(line.split() for line in versions.splitlines())
    if {kernel.package for kernel in kernels} != PACKAGES:
        raise UnknownArtifacts("The validated kernel set differs from the dual-kernel guest.")
    if inputs is None:
        inputs = build_inputs(versions, {kernel.package: kernel.release for kernel in kernels})
    view = {"config_blake2b": topology.config_blake2b, "default": topology.default_package,
            "boot_partition": topology.boot_partition}
    entries = []
    topology_entries = {entry.package: entry for entry in topology.entries}
    for kernel in kernels:
        entry = {"package": kernel.package, "package_version": packages[kernel.package],
                 "release": kernel.release, "kernel_blake2b": kernel.kernel_digest,
                 "initramfs_blake2b": kernel.initramfs_digest, "fallback_blake2b": None}
        if REUSE:
            entry |= {"inputs_sha256": inputs["kernel_inputs_sha256"][kernel.package],
                      "entry_sha256": topology_entries[kernel.package].configuration_sha256}
        entries.append(entry)
    return identities() | {
        "source": source,
        "producer": PRODUCER,
        "inputs_sha256": inputs["inputs_sha256"],
        "boot_view_sha256": hashlib.sha256(encode(view)).hexdigest(),
        "entries": entries,
    } | ({"shared_inputs_sha256": inputs["shared_inputs_sha256"]} if REUSE else {})


def kernel_evidence(record):
    entries = {}
    for entry in record["entries"]:
        package = entry["package"]
        if package in entries:
            raise UnknownArtifacts("Duplicate VM kernel verification record.")
        entries[package] = KernelEvidence(
            release=entry["release"], kernel_hash=entry["kernel_blake2b"],
            initramfs_hash=entry["initramfs_blake2b"], inputs_sha256=entry["inputs_sha256"],
            entry_sha256=entry["entry_sha256"], package_version=entry["package_version"],
        )
    return entries


def sidecar(receipt_bytes, generation):
    return {"schema": 1, "generation": generation, "state": "complete",
            "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest()}


def require_pending(source, generation):
    if (not isinstance(generation, str)
            or not re.fullmatch(r"[a-f0-9]{32}", generation)):
        raise UnknownArtifacts("Guest deployment generation is missing or malformed.")
    root, _ = read_record(ROOT_RECORD)
    esp, _ = read_record(esp_record())
    pending = {"schema": 1, "generation": generation, "state": "pending"}
    if root != pending | {"source": source} | identities() or esp != pending:
        raise UnknownArtifacts("The paired pending records do not match this deployment.")


def write_completion(receipt, generation):
    receipt |= {"schema": 1, "generation": generation, "state": "complete"}
    write_record(esp_record(), sidecar(encode(receipt), generation))
    write_record(ROOT_RECORD, receipt)


def complete():
    # This pinned profile has boot-tested initramfs images whose release may
    # appear only in depmod metadata. Its generated image must still match.
    with inspect_deployment(True, exclusive=True, allow_module_free=True) as (topology, kernels, transaction):
        ticket = active_ticket(transaction)
        generation = ticket["generation"]
        require_pending("alpm", generation)
        staged, _ = read_record(STAGED)
        if (staged.get("generation") != generation
                or staged["images"] != {kernel.release: kernel.initramfs_digest for kernel in kernels}):
            raise UnknownArtifacts("Deployed images do not match a complete set of fresh builds.")
        write_completion(snapshot(topology, kernels), generation)
    print("VM freshness: verified both published images in the same ALPM transaction")


def installer_identity(fd):
    lock = check_inherited_boot_lock(fd)
    pid = os.getppid()
    directory = Path("/proc") / str(pid)
    _, start = _parent_and_start(directory)
    if (not os.path.samestat((directory / "fd" / str(fd)).stat(), lock)
            or _parent_and_start(directory)[1] != start):
        raise UnknownArtifacts("Inherited lock does not belong to the installer process.")
    return [pid, start, fd, lock.st_dev, lock.st_ino]


def prepare_deployment(fd):
    installer = installer_identity(fd)
    if module_dir == PILOT_LIBRARY:
        try:
            require_pilot_integration()
        except UnknownArtifacts as error:
            print(f"Boot check: {error} Image builds can continue.", file=sys.stderr)
            return
    source = "alpm" if DB_LOCK.exists() else "manual"
    if source == "alpm":
        generation = active_ticket()["generation"]
        require_pending(source, generation)
    else:
        generation = mark_pending(source)
    try:
        kernels = package_kernels(command("/usr/bin/pacman", "-Ql")) if REUSE else {}
        inputs = build_inputs(command("/usr/bin/pacman", "-Q"),
                              {package: kernel.release for package, kernel in kernels.items()})
    except (OSError, ValueError, subprocess.SubprocessError, UnknownArtifacts, InvalidArtifacts):
        print("VM freshness: could not capture build inputs before building.", file=sys.stderr)
        inputs = None
    write_record(PREPARED, {"source": source, "generation": generation, "installer": installer,
                            "build_inputs": inputs})
    if source == "alpm":
        print("VM freshness: prepared ALPM deployment under inherited lock")
    else:
        print("VM freshness: marked manual deployment pending")


def read_manifest(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        identity = os.fstat(stream.fileno())
        if (not stat.S_ISREG(identity.st_mode) or identity.st_uid != 0
                or identity.st_mode & 0o022):
            raise UnknownArtifacts("Unexpected deployment manifest ownership or type.")
        data = stream.read(16385)
    if len(data) > 16384 or not data.endswith(b"\n"):
        raise UnknownArtifacts("Incomplete or oversized deployment manifest.")
    header, *lines = data[:-1].decode("ascii").split("\n")
    if header != MANIFEST_HEADER or not lines:
        raise UnknownArtifacts("Unexpected or empty deployment manifest.")
    images = {}
    for line in lines:
        match = re.fullmatch(
            r"([a-zA-Z0-9][a-zA-Z0-9._+-]*)\t([a-zA-Z0-9][a-zA-Z0-9._+-]*)"
            r"\t([a-f0-9]{128})\t([a-f0-9]{128})", line,
        )
        if match is None or match[1] in images:
            raise UnknownArtifacts("Malformed or repeated deployment manifest entry.")
        images[match[1]] = match.groups()[1:]
    return images


def complete_deployment(fd, manifest):
    if module_dir == PILOT_LIBRARY:
        require_pilot_integration()
    prepared, _ = read_record(PREPARED)
    source = prepared["source"]
    if source not in {"alpm", "manual"} or prepared["installer"] != installer_identity(fd):
        raise UnknownArtifacts("No preparation for this installer and boot partition lock.")
    generation = prepared["generation"]
    with inspect_deployment(source == "alpm", inherited_fd=fd,
                            exclusive=True, allow_module_free=True) as (topology, kernels, transaction):
        ticket = active_ticket(transaction) if source == "alpm" else {}
        if source == "alpm" and ticket["generation"] != generation:
            raise UnknownArtifacts("The prepared deployment is from an earlier package transaction.")
        require_pending(source, generation)
        if prepared["build_inputs"] is None:
            raise UnknownArtifacts("The guest build inputs were unavailable before deployment.")
        actual = {kernel.package: (kernel.release, kernel.kernel_digest, kernel.initramfs_digest)
                  for kernel in kernels}
        images = read_manifest(manifest)
        versions = command("/usr/bin/pacman", "-Q")
        inputs = build_inputs(versions, {kernel.package: kernel.release for kernel in kernels})
        if inputs != prepared["build_inputs"]:
            raise UnknownArtifacts("The guest build inputs changed during deployment.")
        receipt = snapshot(topology, kernels, source=source, versions=versions, inputs=inputs)
        reused = ()
        if REUSE:
            previous = ticket.get("previous")
            try:
                reused = reused_kernels(
                    images, kernel_evidence(receipt), targets=ticket.get("targets"),
                    previous=kernel_evidence(previous) if previous else None,
                    shared_inputs_match=bool(previous and previous.get("shared_inputs_sha256")
                                             == receipt["shared_inputs_sha256"]),
                )
            except UnverifiedDeployment as error:
                raise UnknownArtifacts(str(error)) from error
        elif images != actual:
            raise UnknownArtifacts("Deployed images do not match a complete set of fresh builds.")
        write_completion(receipt, generation)
    for package in sorted(reused):
        print(f"VM freshness: reused verified image for {package}")
    if source == "alpm":
        print("VM freshness: verified both published images in the same ALPM transaction")
    else:
        print("VM freshness: verified both published images after a manual rebuild")


def verify(pacman_hook):
    if module_dir == PILOT_LIBRARY:
        require_pilot_integration()
    with inspect_deployment(pacman_hook, allow_module_free=True) as (topology, kernels, transaction):
        receipt, data = read_record(ROOT_RECORD)
        esp, _ = read_record(esp_record())
        source = receipt.get("source")
        if source not in {"alpm", "manual"}:
            raise UnknownArtifacts("Unexpected deployment source.")
        if receipt.get("state") == "pending":
            label = "ALPM" if source == "alpm" else "manual"
            raise UnknownArtifacts(f"Current {label} boot deployment is still pending.")
        generation = receipt.get("generation", "")
        if not re.fullmatch(r"[a-f0-9]{32}", generation):
            raise UnknownArtifacts("Guest deployment generation is missing or malformed.")
        if pacman_hook and (source != "alpm" or active_ticket(transaction)["generation"] != generation):
            raise UnknownArtifacts("The boot receipt is from an earlier package transaction.")
        if (receipt != snapshot(topology, kernels, source=source) | {
            "schema": 1, "generation": generation, "state": "complete",
        } or esp != sidecar(data, generation)):
            raise UnknownArtifacts("Deployment receipt does not match the current boot state.")


def require_pilot_integration():
    for path in (PILOT_HOOK, PILOT_HELPER):
        try:
            status = path.lstat()
            current = path.read_bytes() if stat.S_ISREG(status.st_mode) else None
            expected = (PILOT_LIBRARY / "integration" / path.name).read_bytes()
        except OSError as error:
            raise UnknownArtifacts("The packaged pilot's integration is absent or has changed.") from error
        if (status.st_uid != 0 or status.st_mode & 0o022
                or current != expected):
            raise UnknownArtifacts("The packaged pilot's integration is absent or has changed.")


def configure_pilot(enable):
    if module_dir != PILOT_LIBRARY or DB_LOCK.exists():
        raise UnknownArtifacts("Pilot activation needs the installed package outside a transaction.")
    files = [(path, (PILOT_LIBRARY / "integration" / path.name).read_bytes(), mode)
             for path, mode in ((PILOT_HOOK, 0o644), (PILOT_HELPER, 0o755))]
    if not enable:
        for path, content, _ in files:
            if path.is_symlink() or (path.exists() and (not path.is_file() or path.read_bytes() != content)):
                raise UnknownArtifacts(f"Refusing to remove a changed pilot file: {path}")
        for path, _, _ in reversed(files):
            path.unlink(missing_ok=True)
        return

    if (PILOT_INSTALLER.resolve(strict=True) != PILOT_INSTALLER
            or hashlib.sha256(PILOT_INSTALLER.read_bytes()).hexdigest() != PILOT_INSTALLER_HASH):
        raise UnknownArtifacts("The installed Limine writer differs from the tested pilot revision.")
    if any(path.is_symlink() or path.exists() for path, _, _ in files):
        raise UnknownArtifacts("A pilot hook or helper is already present.")
    created = []
    try:
        for path, content, mode in files:
            if path.parent.resolve(strict=True) != path.parent:
                raise UnknownArtifacts(f"Refusing a symlinked pilot install directory: {path.parent}")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, mode)
            created.append(path)
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(content)
    except (OSError, UnknownArtifacts):
        for path in reversed(created):
            path.unlink()
        raise


def main(args):
    protocol = args in (["--protocol=1"], ["--protocol=1", "--pacman-hook"])
    status = 0
    try:
        require_guest()
        if protocol:
            verify(len(args) == 2)
        elif args in (["pilot-enable"], ["pilot-disable"]):
            configure_pilot(args == ["pilot-enable"])
        elif args == ["begin"]:
            begin()
        elif args == ["complete"]:
            complete()
        elif len(args) == 3 and args[0] == "built":
            built(args[1], args[2])
        elif len(args) == 2 and args[0] == "deployment-prepare":
            prepare_deployment(int(args[1]))
        elif len(args) == 3 and args[0] == "deployment-complete":
            complete_deployment(int(args[1]), args[2])
        elif args != ["verify-guest"]:
            raise UnknownArtifacts("Unsupported guest deployment command.")
    except (InvalidArtifacts, TopologyInvalid) as error:
        print(f"Boot check: {error}", file=sys.stderr)
        status = 1
    except (UnknownArtifacts, TopologyUnknown) as error:
        print(f"Boot check: {error}", file=sys.stderr)
        status = 2
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        print(f"Boot check: guest freshness check could not finish ({type(error).__name__}).",
              file=sys.stderr)
        status = 2
    if protocol:
        print(f"cachyos-boot-check-v1:{('valid', 'invalid', 'unknown')[status]}")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
