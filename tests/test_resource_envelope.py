from dataclasses import replace
import sys
import unittest
from unittest.mock import patch

from cognitive_os.resource_envelope import (
    Capacity, Workload, MeasuredPeak, Policy, GIB, assess, collect_capacity)
from cognitive_os.inventory import probe_host_memory


class ResourceEnvelope(unittest.TestCase):
    def setUp(self):
        self.c = Capacity(32*GIB,26*GIB,24*GIB,22*GIB,100)
        self.w = Workload("a"*64,16384,"gpu")
        self.p = MeasuredPeak(self.w,(4*GIB,5*GIB,4*GIB),(13*GIB,14*GIB,15*GIB),True,True)

    def plan(self,c=None,w=None,p=None,**kw):
        return assess(c or self.c,w or self.w,p if p is not None else self.p,
                      now_ns=kw.pop("now_ns",110),reservation_free=kw.pop("free",True),**kw)

    def test_desktop_capacity_is_advisory_only(self):
        r=self.plan()
        self.assertEqual(r["decision"],"fits_measured_envelope")
        self.assertEqual(r["gpu_budget_bytes"],19*GIB)
        self.assertEqual(r["gpu_required_bytes"],18*GIB)
        self.assertEqual(r["ram_required_bytes"],6*GIB)
        self.assertFalse(r["execution_authorized"] or r["cap_enforced"])

    def test_pressure_defers_without_evicting(self):
        self.assertEqual(self.plan(c=replace(self.c,gpu_available=20*GIB))["reason"],"insufficient_gpu_headroom")
        self.assertEqual(self.plan(c=replace(self.c,ram_available=12*GIB))["reason"],"insufficient_ram_headroom")
        for free in (False,None,1):
            self.assertEqual(self.plan(free=free)["reason"],"reservation_not_confirmed_free")

    def test_stale_missing_and_invalid(self):
        for x in (replace(self.c,ram_available=None),replace(self.c,ram_available=33*GIB)):
            self.assertEqual(self.plan(c=x)["decision"],"probe_only")
        for now in (99,20_000_000_000):
            self.assertEqual(self.plan(now_ns=now)["decision"],"probe_only")
        self.assertEqual(self.plan(c=replace(self.c,gpu_available=None))["reason"],"missing_gpu_capacity")
        self.assertEqual(self.plan(policy=Policy(gpu_reserve=0))["decision"],"probe_only")

    def test_exact_profile_identity_and_workload(self):
        for w in (replace(self.w,context_tokens=32768),replace(self.w,binding="b"*64)):
            self.assertEqual(self.plan(w=w)["decision"],"probe_only")
        for profile in (replace(self.p,full_workload=False),replace(self.p,completed_release=False),
                        replace(self.p,ram_deltas=(1,)),replace(self.p,gpu_deltas=(0,1,2))):
            self.assertEqual(self.plan(p=profile)["reason"],"matching_released_peak_profile_required")
        self.assertEqual(assess(self.c,self.w,None,now_ns=110,reservation_free=True)["decision"],"probe_only")

    def test_cpu_fallback_does_not_infer_gpu_availability(self):
        w=Workload("b"*64,4096,"cpu")
        c=replace(self.c,gpu_total=None,gpu_available=None)
        p=MeasuredPeak(w,(GIB,2*GIB,GIB),(0,0,0),True,True)
        r=self.plan(c=c,w=w,p=p)
        self.assertEqual(r["decision"],"fits_measured_envelope")
        self.assertIsNone(r["gpu_budget_bytes"])
        self.assertEqual(self.plan(c=c,w=w,p=replace(p,gpu_deltas=(1,1,1)))["decision"],"probe_only")

    def test_probe_no_models_and_unknown_multiple_gpu(self):
        with patch("cognitive_os.inventory.probe_host_memory",return_value={"total_bytes":32*GIB,"available_bytes":24*GIB}), \
             patch("cognitive_os.inventory.probe_nvidia",return_value={"status":"ok","devices":[
                {"memory_total_mib":24576,"memory_free_mib":20480,"name":"not returned"}]}):
            c=collect_capacity()
            self.assertEqual(c.gpu_total,24*GIB)
            self.assertEqual(c.gpu_available,20*GIB)
            self.assertNotIn("not returned",repr(c))
        with patch("cognitive_os.inventory.probe_nvidia",return_value={"status":"ok","devices":[{},{}]}):
            self.assertIsNone(collect_capacity().gpu_total)

    @unittest.skipUnless(sys.platform=="win32" or sys.platform.startswith("linux"),"native probe")
    def test_actual_native_ram_probe(self):
        r=probe_host_memory()
        self.assertEqual(r["status"],"ok")
        self.assertGreater(r["total_bytes"],0)
        self.assertGreaterEqual(r["available_bytes"],0)
        self.assertLessEqual(r["available_bytes"],r["total_bytes"])
