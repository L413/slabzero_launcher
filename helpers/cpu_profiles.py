from pathlib import Path


PROFILES = {
    "Battery Saver": ("powersave",),
    "Balanced": ("schedutil", "ondemand"),
    "Turbo": ("performance",),
}


def is_radxa():
    try:
        model = Path("/proc/device-tree/model").read_text(encoding="utf-8").lower()
    except (OSError, UnicodeError):
        return False
    return "radxa" in model and "zero 3" in model


def apply_profile(profile, root="/sys/devices/system/cpu/cpufreq", on_device=None):
    if profile not in PROFILES:
        raise ValueError(f"Unknown CPU profile: {profile}")
    if on_device is None:
        on_device = is_radxa()
    if not on_device:
        return "Desktop: profile saved; CPU unchanged"
    policies = sorted(Path(root).glob("policy[0-9]*"))
    if not policies:
        raise RuntimeError("CPU frequency policies are unavailable")
    changes = []
    for policy in policies:
        available = (policy / "scaling_available_governors").read_text().split()
        governor = next((name for name in PROFILES[profile] if name in available), None)
        if governor is None:
            raise RuntimeError(f"No supported {profile} governor for {policy.name}")
        target = policy / "scaling_governor"
        changes.append((target, target.read_text().strip(), governor))
    applied = []
    try:
        for target, previous, governor in changes:
            target.write_text(governor)
            applied.append((target, previous))
    except OSError as error:
        failures = []
        for target, previous in reversed(applied):
            try:
                target.write_text(previous)
            except OSError as rollback_error:
                failures.append(f"{target}: {rollback_error}")
        detail = f"CPU profile could not be applied: {error}"
        if failures:
            detail += "; rollback failed: " + "; ".join(failures)
        raise RuntimeError(detail) from error
    return f"{profile} applied"
