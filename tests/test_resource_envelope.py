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


class ResourceRecovery(unittest.TestCase):
    def setUp(self):
        self.before=Capacity(32*GIB,12*GIB,24*GIB,8*GIB,100)
        self.after=tuple(replace(self.before,ram_available=16*GIB,gpu_available=18*GIB,
                                 sampled_ns=t) for t in (200,600_000_000,1_200_000_000))

    def check(self,after=None,**kw):
        from cognitive_os.resource_envelope import assess_recovery
        return assess_recovery(self.before,self.after if after is None else after,
                               expected_ram=kw.pop("expected_ram",3*GIB),
                               expected_gpu=kw.pop("expected_gpu",9*GIB),
                               no_resident=kw.pop("no_resident",True),
                               now_ns=kw.pop("now_ns",1_300_000_000),**kw)

    def test_recovery_is_observed_not_permission(self):
        r=self.check()
        self.assertEqual(r["decision"],"observed_recovery")
        self.assertEqual(r["minimum_observed_gpu_reclaimed_bytes"],10*GIB)
        self.assertFalse(r["release_authorized"] or r["execution_authorized"])

    def test_worst_sample_and_signed_negative_delta(self):
        transient=list(self.after)
        transient[1]=replace(transient[1],gpu_available=7*GIB)
        r=self.check(tuple(transient))
        self.assertEqual(r["decision"],"unknown")
        self.assertEqual(r["minimum_observed_gpu_reclaimed_bytes"],-GIB)
        self.assertFalse(r["release_authorized"])

    def test_no_assumptions_about_missing_or_stale_samples(self):
        for after in (self.after[:2],(self.after[0],self.after[0],self.after[2]),
                      (self.after[0],replace(self.after[1],gpu_total=25*GIB),self.after[2]),
                      (self.after[0],replace(self.after[1],gpu_available=None),self.after[2])):
            self.assertEqual(self.check(after)["decision"],"unknown")
        self.assertEqual(self.check(no_resident=False)["decision"],"unknown")
        self.assertEqual(self.check(now_ns=20_000_000_000)["decision"],"unknown")
        self.assertEqual(self.check(expected_ram=0,expected_gpu=0)["decision"],"unknown")
        fast=tuple(replace(c,sampled_ns=t) for c,t in zip(self.after,(200,300,400)))
        self.assertEqual(self.check(fast)["reason"],"recovery_observation_window_too_short")
        cpu=tuple(replace(c,gpu_total=None,gpu_available=None) for c in self.after)
        r=self.check(cpu,expected_gpu=0)
        self.assertEqual(r["decision"],"observed_recovery")
        self.assertIsNone(r["minimum_observed_gpu_reclaimed_bytes"])
