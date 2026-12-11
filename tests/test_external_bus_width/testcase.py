import os

from ..lib.base_testcase import BaseTestCase


class TestExternalBusWidth(BaseTestCase):
    """
    Regblocks that only contain external components shall still get a CPUIF
    bus width that matches the external objects actually in the design.
    """
    def setUp(self) -> None:
        # Stub usual pre-test setup
        pass

    def _generate(self, rdl_file: str) -> None:
        self.rdl_file = rdl_file
        self.export_regblock()

    def _read_module(self) -> str:
        with open(os.path.join(self.get_run_dir(), "regblock.sv"), encoding="utf-8") as f:
            return f.read()

    def _read_package(self) -> str:
        with open(os.path.join(self.get_run_dir(), "regblock_pkg.sv"), encoding="utf-8") as f:
            return f.read()

    def test_pure_external_32bit(self) -> None:
        self._generate("ext32.rdl")
        pkg = self._read_package()
        module = self._read_module()

        # Bus width is inferred from the 32-bit external objects
        self.assertIn("REGBLOCK_DATA_WIDTH = 32", pkg)

        # External access tracking outputs are present.
        # One target bit per external object (mem1, blk)
        self.assertIn("output logic external_access_pending", module)
        self.assertIn("output logic [1:0] external_access_target", module)
        self.assertIn("output logic external_access_is_wr", module)
        self.assertIn("output logic [3:0] external_access_byteen", module)
        self.assertIn("assign external_access_req_strobe[0] = decoded_reg_strb.mem1;", module)
        self.assertIn("assign external_access_req_strobe[1] = decoded_reg_strb.blk;", module)

    def test_pure_external_64bit(self) -> None:
        self._generate("ext64.rdl")
        pkg = self._read_package()
        module = self._read_module()

        # Bus width is inferred from the 64-bit external objects
        self.assertIn("REGBLOCK_DATA_WIDTH = 64", pkg)

        # External access tracking outputs are present.
        # One target bit per external object (mem1, ext_reg, blk)
        self.assertIn("output logic external_access_pending", module)
        self.assertIn("output logic [2:0] external_access_target", module)
        self.assertIn("output logic external_access_is_wr", module)
        self.assertIn("output logic [7:0] external_access_byteen", module)
        self.assertIn("assign external_access_req_strobe[0] = decoded_reg_strb.mem1;", module)
        self.assertIn("assign external_access_req_strobe[1] = decoded_reg_strb.ext_reg;", module)
        self.assertIn("assign external_access_req_strobe[2] = decoded_reg_strb.blk;", module)

    def test_mixed_internal_external(self) -> None:
        self._generate("mixed.rdl")
        pkg = self._read_package()
        module = self._read_module()

        # 64-bit external register widens the bus even though the only
        # internal register is 32 bits
        self.assertIn("REGBLOCK_DATA_WIDTH = 64", pkg)
        self.assertIn("output logic [0:0] external_access_target", module)
