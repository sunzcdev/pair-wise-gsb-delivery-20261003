from ..lib.sim_testcase import SimTestCase


class TestSparseArrayTerminalTuple(SimTestCase):
    """
    Exercise the concrete 2D sparse array (six members at 0x20..0xC0 with a
    32-byte stride), the cross-row hole at 0x64..0x7F, the inter-column slots,
    the independent ``after_reg`` at 0x100 and the outside region at 0x104,
    with bad-address error generation enabled.

    The generated ``address_terminal`` tuple exposes the real row/column,
    actual offset, gap class and SW qualification for the current selection;
    ``terminal_published`` retains the identity of the last accepted result so
    that a later same-low-address selection cannot rewrite an already
    published legal result or gap error.
    """

    rdl_file = "regblock.rdl"
    err_if_bad_addr = True

    def test_sparse_array_terminal_tuple(self) -> None:
        self.run_test()
