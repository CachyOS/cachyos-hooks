#!/usr/bin/env bash
set -euo pipefail

repository=$(cd -- "$(dirname -- "$0")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
cd "$scratch"
mkdir bin

# Substitute the installed paths in a disposable copy.
sed 's|/usr/bin/cachyos-boot-check|./bin/cachyos-boot-check|g
     s|/etc/pacman.d/hooks/05-cachyos-boot-deployment-pending.hook|./pending.hook|g' \
    "$repository/cachyos-reboot-required" >reboot-required

cat >bin/cachyos-boot-check <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>checks
printf '%b' "$CHECK_REPLY"
exit "$CHECK_STATUS"
EOF
cat >bin/grep <<'EOF'
#!/usr/bin/env bash
printf '%s\n' linux-cachyos-lts
EOF
cat >bin/busctl <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$@" >>bus
if [[ $* == *' status '* ]]; then
    exit "${TEST_BUS_STATUS:-0}"
fi
EOF
cat >bin/users <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "${TEST_SESSION_USER:-}"
EOF
cat >bin/mount <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x bin/*

export LC_ALL=C PATH="$scratch/bin:$PATH" TEST_SESSION_USER=desktop-user
export CHECK_STATUS CHECK_REPLY
valid='cachyos-boot-check-v1:valid\n'
invalid='cachyos-boot-check-v1:invalid\n'
unknown='cachyos-boot-check-v1:unknown\n'
running_kernel='linux-cachyos-lts'
kernel_path='usr/lib/modules/6.18.67-1-cachyos-lts/modules.builtin'

run_hook() {
    CHECK_STATUS=$1 CHECK_REPLY=$2
    shift 2
    : >checks
    : >bus
    printf '%s\n' "$@" | bash ./reboot-required >stdout 2>stderr
    [[ ! -s stdout ]]
}

assert_check() {
    [[ $(<checks) == '--protocol=1 --pacman-hook' ]]
}

assert_advice() {
    [[ $(<stderr) == '==> INFO: Reboot is recommended due to the upgrade of core system package(s).' ]]
    [[ $(<bus) == *$'\nsystem-reboot\nReboot recommended!\n'* ]]
}

assert_warning() {
    [[ $(<stderr) == "==> WARNING: $1" ]]
    [[ $(<bus) == *$'\ndialog-warning\n'* && $(<bus) != *'system-reboot'* ]]
}

# Boot paths can fire on a system that has not opted in.
run_hook 2 "$unknown" mesa "$kernel_path"
[[ ! -s checks ]]
assert_advice

run_hook 2 "$unknown" "$kernel_path"
[[ ! -s checks && ! -s stderr && ! -s bus ]]

ln -s /dev/null pending.hook
run_hook 2 "$unknown" "$running_kernel" "$kernel_path"
[[ ! -s checks ]]
assert_advice
rm -- pending.hook
touch pending.hook

# A path later in the target stream must still gate the earlier recommendation.
run_hook 1 "$invalid" "$running_kernel" "$kernel_path"
assert_check
assert_warning 'Boot consistency checks found a problem. Repair and verify the boot configuration before rebooting.'

run_hook 0 "$valid" "$running_kernel" "$kernel_path"
assert_check
assert_advice

# Boot-only changes are checked without creating new affirmative advice.
run_hook 0 "$valid" "$kernel_path"
assert_check
[[ ! -s stderr && ! -s bus ]]

run_hook 1 "$invalid" btrfs-progs "$kernel_path"
assert_check
assert_warning 'Boot consistency checks found a problem. Repair and verify the boot configuration before rebooting.'

# An opted-in system gets a fresh check before any reboot advice.
run_hook 2 "$unknown" mesa
assert_check
assert_warning 'Verify the boot configuration before rebooting.'

export TEST_BUS_STATUS=1
run_hook 0 "$valid" mesa
assert_check
assert_advice
[[ $(<bus) == *$'\n--timeout=2\n'* ]]
unset TEST_BUS_STATUS

run_hook 0 "$valid" btrfs-progs
[[ ! -s checks && ! -s stderr && ! -s bus ]]

for response in "${valid}\\n" "${valid}extra\\n" 'cachyos-boot-check-v1:valid' \
    'cachyos-boot-check-v1:vali\000d\n' 'cachyos-boot-check-v2:valid\n' ''; do
    run_hook 0 "$response" "$running_kernel" "$kernel_path"
    assert_check
    assert_warning 'Verify the boot configuration before rebooting.'
done

for status in 1 2 126 143; do
    run_hook "$status" "$valid" "$running_kernel" "$kernel_path"
    assert_check
    assert_warning 'Verify the boot configuration before rebooting.'
done

# Terminal feedback remains visible with no desktop session or validator.
TEST_SESSION_USER=''
rm -- bin/cachyos-boot-check
run_hook 0 "$valid" "$kernel_path"
[[ ! -s checks && ! -s bus ]]
[[ $(<stderr) == '==> WARNING: Verify the boot configuration before rebooting.' ]]
