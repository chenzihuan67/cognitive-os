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
