#
# This file is part of LiteSPI
#
# Copyright (c) 2020 Antmicro <www.antmicro.com>
# SPDX-License-Identifier: BSD-2-Clause

from migen import *
from migen.genlib.cdc import MultiReg

from litex.build.io import SDRTristate

# Core <-> PHY Layouts -----------------------------------------------------------------------------

"""
Stream layout for LiteSPICore->PHY connection:
data - flash byte address when cmd=1, data to transmit when cmd=2, unused in cmd=0
len - xfer length (in bits)
width - xfer width (1/2/4/8)
mask - dq output enable control (1 enables a output on a particular pin)
"""
spi_core2phy_layout = [
    ("data", 32),
    ("len",   6),
    ("width", 4),
    ("mask",  8),
    ("clk_div", 10),
]
"""
Stream layout for PHY->LiteSPICore connection
data - 32-bits of data from flash
"""
spi_phy2core_layout = [
    ("data", 32),
]

MMAP_DEFAULT_TIMEOUT = 256


# Helpers ------------------------------------------------------------------------------------------

class ResyncReg(Module):
    def __init__(self, src, dst, clock_domain):
        if clock_domain == "sys":
            self.comb += dst.eq(src)
        else:
            self.specials += MultiReg(src, dst, clock_domain)


# WP#/HOLD# ----------------------------------------------------------------------------------------

def _opcode_widths(opcode):
    from litespi.opcodes import SpiNorFlashOpCodes
    cfg      = SpiNorFlashOpCodes()
    cfg.name = SpiNorFlashOpCodes.name_from_value(SpiNorFlashOpCodes, opcode)
    return [int(cfg.cmd_width), int(cfg.addr_width), int(cfg.data_width)]

def spi_wp_hold_x1(pads):
    """Hold the WP#/HOLD# pads of x1 pads high (write protect and hold released): x1 transfers never
    use them."""
    return [getattr(pads, name).eq(1) for name in ["wp", "hold"] if hasattr(pads, name)]

def spi_wp_hold_x1_tristate(pads, oe):
    """Tristates holding the WP#/HOLD# pads of x1 pads high while oe is set: on a bus shared with
    another target, they are only driven while this target is selected and stay high-impedance
    otherwise, so the other target can use the lines."""
    return [SDRTristate(io=getattr(pads, name), o=1, oe=oe) for name in ["wp", "hold"] if hasattr(pads, name)]

def spi_wp_hold_x4_mask(bus_width, flash, oe=None):
    """Mask of the DQ lines to hold high on x4 pads: DQ2/DQ3 are WP#/HOLD# when the read and program
    commands of the module use 1 or 2 lines only (quad enable never set). 0 when the module is
    unknown or uses DQ2/DQ3 for data. With oe (bus shared with another target), the mask only
    applies while oe is set, so DQ2/DQ3 are released when this target is not selected."""
    if (bus_width != 4) or (flash is None):
        return 0
    widths = _opcode_widths(flash.read_opcode)
    if getattr(flash, "program_opcode", None) is not None:
        widths += _opcode_widths(flash.program_opcode)
    mask = 0b1100 if max(widths) <= 2 else 0
    if oe is not None:
        mask = mask & Replicate(oe, bus_width)
    return mask
