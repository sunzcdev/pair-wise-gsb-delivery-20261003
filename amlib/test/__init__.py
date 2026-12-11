#
# This file has been partly adapted from the glasgow project
#
# Copyright (C) 2018 whitequark@whitequark.org
#
# SPDX-License-Identifier: Apache-2.0

import functools
import unittest

from amaranth import Elaboratable
from amaranth.sim import Simulator

from .utils import GatewareTestCase, sync_test_case

__all__ = ["GatewareTestCase", "sync_test_case", "simulation_test"]

# ``amaranth.compat`` was removed in amaranth 0.5.  The legacy
# ``simulation_test`` helper only exists for old compatibility modules, so its
# compat-dependent imports are made optional: modern tests keep working even
# when the compat layer is unavailable.
try:
    from amaranth.compat import Module as CompatModule, run_simulation as compat_run_simulation
    _HAS_COMPAT = True
except ModuleNotFoundError:  # pragma: no cover - depends on amaranth version
    CompatModule = None
    compat_run_simulation = None
    _HAS_COMPAT = False

def simulation_test(case=None, **kwargs):
    def configure_wrapper(case):
        @functools.wraps(case)
        def wrapper(self):
            if not _HAS_COMPAT:
                raise unittest.SkipTest(
                    "amaranth.compat is not available in this amaranth version")
            if hasattr(self, "configure"):
                self.configure(self.tb, **kwargs)
            def setup_wrapper():
                if hasattr(self, "simulationSetUp"):
                    yield from self.simulationSetUp(self.tb)
                yield from case(self, self.tb)
            if isinstance(self.tb, CompatModule):
                compat_run_simulation(self.tb, setup_wrapper(), vcd_name="test.vcd")
            if isinstance(self.tb, Elaboratable):
                sim = Simulator(self.tb)
                with sim.write_vcd(vcd_file=open("test.vcd", "w")):
                    sim.add_clock(1e-8)
                    sim.add_sync_process(setup_wrapper)
                    sim.run()
        return wrapper

    if case is None:
        return configure_wrapper
    else:
        return configure_wrapper(case)
