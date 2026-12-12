#
# This file is part of LiteI2C.
#
# Copyright (c) 2024 Fin Maaß <f.maass@vogl-electronic.com>
# SPDX-License-Identifier: BSD-2-Clause

from migen import *
from migen.genlib.cdc import MultiReg

# Core <-> PHY Layouts -----------------------------------------------------------------------------

"""
Stream layout for LiteI2CCore->PHY connection:
data - data to be transmitted (up to 4 bytes, first byte on the bus in the most significant
       byte used by ``len_tx``)
addr - slave address
len_tx - number of bytes to transmit in this element (0..255; more than 4 uses the legacy
         4-byte chunk hand-off through another element)
len_rx - number of bytes to receive in this element (0..255): the PHY streams one status
         record per completed 4-byte word, then a final record for the remainder, all within
         the same wire transaction
"""
i2c_core2phy_layout = [
    ("data",     32),
    ("addr",     7),
    ("len_tx",   8),
    ("len_rx",   8),
    ("recover",  1)
]
"""
Stream layout for PHY->LiteI2CCore connection
data - received data word (up to 4 bytes, first received byte in the most significant byte;
       the final record of a short remainder packs its bytes in the low ``len_rx % 4`` bytes)
nack - NACK signal (target rejected the address or a transmitted byte)
bus_error - bus error signal
unfinished_tx - a 4-byte TX chunk was accepted, another TX element is expected
unfinished_rx - an intermediate RX word record: more records of the same transaction follow
                (the terminal record of the transaction clears it)
"""
i2c_phy2core_layout = [
    ("data",      32),
    ("nack",       1),
    ("bus_error",  1),
    ("unfinished_tx", 1),
    ("unfinished_rx", 1)
]

# Helpers ------------------------------------------------------------------------------------------

class ResyncReg(Module):
    def __init__(self, src, dst, clock_domain):
        if clock_domain == "sys":
            self.comb += dst.eq(src)
        else:
            self.specials += MultiReg(src, dst, clock_domain)
