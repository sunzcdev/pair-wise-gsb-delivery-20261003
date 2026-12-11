from ..lib.sim_testcase import SimTestCase


class Test(SimTestCase):
    """
    A software-writable field that spans multiple sub-words of a wide,
    non-buffered register is supported. Each sub-word write is applied only to
    the slice of the field carried by that sub-word; all other slices retain
    their prior legal value. The whole-word atomic case is still served by
    write double-buffering.
    """

    def test_dut(self) -> None:
        self.run_test()
