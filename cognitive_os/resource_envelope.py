"""Advisory measured capacity planning; neither a reservation nor permission to load.

No model paths, provider identities, process lists, data, or network access.
All byte measurements are supplied by trusted local owner instrumentation.
"""
from dataclasses import dataclass
import re
import time

GIB = 1024**3
MIB = 1024**2


@dataclass(frozen=True)
class Capacity:
    ram_total: int | None
    ram_available: int | None
    gpu_total: int | None
    gpu_available: int | None
    sampled_ns: int


@dataclass(frozen=True)
class Workload:
    # Local opaque SHA-256 binding of device/runtime, weights, quantization,
    # context, batch, cache type, offload, concurrency and workload settings.
    binding: str
    context_tokens: int
    mode: str  # cpu or gpu


@dataclass(frozen=True)
class MeasuredPeak:
    workload: Workload
    ram_deltas: tuple[int, ...]  # maximum observed increase per complete run
    gpu_deltas: tuple[int, ...]
    full_workload: bool
    completed_release: bool


@dataclass(frozen=True)
class Policy:
    # Generic desktop starting values, not actual utilization measurements.
    ram_reserve: int = 8 * GIB
    gpu_reserve: int = 3 * GIB
    safety_percent: int = 20
    max_age_ns: int = 15_000_000_000
    recovery_min_span_ns: int = 1_000_000_000


def _integer(x, minimum=0):
    return type(x) is int and x >= minimum


def _valid_workload(w):
    return (type(w) is Workload and type(w.binding) is str and
            re.fullmatch("[0-9a-f]{64}", w.binding) is not None and
            _integer(w.context_tokens, 1) and w.mode in ("cpu", "gpu"))


def assess(capacity, workload, measured, *, reservation_free, policy=Policy(), now_ns=None):
    """Fail closed to a probe or defer when unknown. Does not start/stop anything.

    A positive result means only that *past* measurements plus headroom fit
    current observed capacity. It is not a guaranteed upper bound on inference,
    evidence of answer quality, or authority to reserve, run, or evict another job.
    """
    now_ns = time.monotonic_ns() if now_ns is None else now_ns
    result = {"schema":"resource-envelope:1", "decision":"probe_only",
              "execution_authorized":False, "cap_enforced":False,
              "ram_budget_bytes":None, "gpu_budget_bytes":None,
              "ram_required_bytes":None, "gpu_required_bytes":None}
    def verdict(decision, reason):
        return {**result, "decision":decision, "reason":reason}

    if (type(policy) is not Policy or not _integer(policy.ram_reserve, 1) or
            not _integer(policy.gpu_reserve, 1) or not _integer(policy.safety_percent, 1) or
            policy.safety_percent > 100 or not _integer(policy.max_age_ns, 1) or
            not _integer(now_ns)):
        return verdict("probe_only", "invalid_policy_or_clock")
    if not _valid_workload(workload):
        return verdict("probe_only", "invalid_workload")
    if reservation_free is not True:
        return verdict("defer", "reservation_not_confirmed_free")
    if (type(capacity) is not Capacity or not _integer(capacity.sampled_ns) or
            not 0 <= now_ns-capacity.sampled_ns <= policy.max_age_ns or
            not _integer(capacity.ram_total, 1) or not _integer(capacity.ram_available) or
            capacity.ram_available > capacity.ram_total):
        return verdict("probe_only", "stale_or_missing_host_capacity")
    result["ram_budget_bytes"] = max(0, capacity.ram_available-policy.ram_reserve)
    if workload.mode == "gpu":
        if (not _integer(capacity.gpu_total, 1) or not _integer(capacity.gpu_available) or
                capacity.gpu_available > capacity.gpu_total):
            return verdict("probe_only", "missing_gpu_capacity")
        result["gpu_budget_bytes"] = max(0, capacity.gpu_available-policy.gpu_reserve)
    if (type(measured) is not MeasuredPeak or measured.workload != workload or
            measured.full_workload is not True or measured.completed_release is not True or
            type(measured.ram_deltas) is not tuple or type(measured.gpu_deltas) is not tuple or
            not 3 <= len(measured.ram_deltas) <= 64 or
            len(measured.ram_deltas) != len(measured.gpu_deltas) or
            not all(_integer(x, 1) for x in measured.ram_deltas) or
            not all(_integer(x) for x in measured.gpu_deltas) or
            (workload.mode == "gpu" and min(measured.gpu_deltas) == 0) or
            (workload.mode == "cpu" and any(measured.gpu_deltas))):
        return verdict("probe_only", "matching_released_peak_profile_required")
    # Exact integer ceiling, preserving even extreme values and avoiding floats.
    def margin(peak):
        return (peak*(100+policy.safety_percent)+99)//100
    result["ram_required_bytes"] = margin(max(measured.ram_deltas))
    result["gpu_required_bytes"] = margin(max(measured.gpu_deltas))
    if result["ram_required_bytes"] > result["ram_budget_bytes"]:
        return verdict("defer", "insufficient_ram_headroom")
    if workload.mode == "gpu" and result["gpu_required_bytes"] > result["gpu_budget_bytes"]:
        return verdict("defer", "insufficient_gpu_headroom")
    return verdict("fits_measured_envelope", "observed_peak_with_margin")


def collect_capacity():
    """Read only OS memory counters and existing NVIDIA discovery, no model load.

    Missing / multidevice NVIDIA data is deliberately unknown. GPU utilization
    is not proof of exclusive access and is never used as a reservation signal.
    """
    from .inventory import probe_host_memory, probe_nvidia
    sampled = time.monotonic_ns()
    ram = probe_host_memory()
    rows = probe_nvidia()
    devices = rows.get("devices", [])
    gpu = devices[0] if rows.get("status")=="ok" and len(devices)==1 else {}
    def mib(key):
        val = gpu.get(key)
        return val*MIB if _integer(val) else None
    return Capacity(ram.get("total_bytes"), ram.get("available_bytes"),
                    mib("memory_total_mib"), mib("memory_free_mib"), sampled)


def assess_recovery(before, observations, *, expected_ram, expected_gpu, no_resident,
                    now_ns=None, policy=Policy()):
    """Advisory post-unload check, independent of engine's claimed unload success.

    Use the worst of at least three fresh observations; external pressure may
    make recovery unprovable. No polling here, no unload, no state transition.
    Expected deltas must come from trusted local instrumentation, not a model.
    """
    now_ns = time.monotonic_ns() if now_ns is None else now_ns
    def result(decision, reason, ram=None, gpu=None):
        return {"schema":"resource-recovery:1","decision":decision,"reason":reason,
                "minimum_observed_ram_reclaimed_bytes":ram,"minimum_observed_gpu_reclaimed_bytes":gpu,
                "release_authorized":False,"execution_authorized":False}
    if no_resident is not True:
        return result("unknown","independent_no_resident_confirmation_required")
    if (type(policy) is not Policy or not _integer(policy.max_age_ns,1) or not _integer(now_ns) or
            not _integer(policy.recovery_min_span_ns,1) or policy.recovery_min_span_ns>policy.max_age_ns or
            not _integer(expected_ram) or not _integer(expected_gpu) or
            expected_ram+expected_gpu == 0 or type(observations) is not tuple or
            not 3 <= len(observations) <= 16):
        return result("unknown","invalid_recovery_profile")
    # Every sample describes the same physical capacity, in one boot clock.
    def valid(c):
        return (type(c) is Capacity and _integer(c.sampled_ns) and c.sampled_ns <= now_ns and
                _integer(c.ram_total,1) and _integer(c.ram_available) and c.ram_available <= c.ram_total and
                (expected_gpu==0 or (_integer(c.gpu_total,1) and _integer(c.gpu_available) and
                                      c.gpu_available <= c.gpu_total)))
    if not valid(before) or not all(valid(c) for c in observations):
        return result("unknown","unverified_capacity")
    if (now_ns-before.sampled_ns > 8*policy.max_age_ns or
            any(now_ns-c.sampled_ns>policy.max_age_ns for c in observations) or
            any(c.ram_total!=before.ram_total or
                (expected_gpu and c.gpu_total!=before.gpu_total) for c in observations)):
        return result("unknown","stale_or_changed_capacity")
    clocks=[before.sampled_ns]+[c.sampled_ns for c in observations]
    if any(a>=b for a,b in zip(clocks,clocks[1:])):
        return result("unknown","nonincreasing_observation")
    if clocks[-1]-clocks[1] < policy.recovery_min_span_ns:
        return result("unknown","recovery_observation_window_too_short")
    # Require strictly positive evidence of the requested recovery. Signed
    # Python subtraction matters: free memory can fall, not only increase.
    ram=min(c.ram_available-before.ram_available for c in observations)
    gpu=min(c.gpu_available-before.gpu_available for c in observations) if expected_gpu else None
    if (expected_ram and ram<expected_ram) or (expected_gpu and gpu<expected_gpu):
        return result("unknown","recovery_not_observed",ram,gpu)
    return result("observed_recovery","stable_observed_minimum",ram,gpu)
