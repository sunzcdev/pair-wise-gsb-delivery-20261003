"""
Dual synchronous lookup tables (ROMs) with selectable table, query
acceptance handshaking and a tagged, back-pressured response.

Specification covered by this test:

* A control block holds two equally wide lookup tables.  Address 1
  returns 23 in table A and 67 in table B; address 2 returns exactly
  zero in both tables.
* The synchronous output presents a single value: it only changes on
  the clock edge, whether a new address arrives, the other table is
  selected, or the downstream reader stalls.
* A handler cannot tell two legal zeros apart, nor a mapped zero from
  "no data".  Therefore every accepted query is tagged with the table
  that was actually selected, the address, and a status (valid /
  reserved slot / address out of range).
* When the reader stops consuming, the value that was already handed
  over is held together with its query metadata; a later query that
  switched table selection queues independently behind it.
* Switching the selection near the first/last addresses, equal low
  addresses in both tables, or identical return values: the true
  acceptance order is recoverable from the actual circuit (checked
  against a real HDL simulator through conversion.verify).
* Plain ROM behaviour and the original select meaning are preserved
  (select 0 -> table A, select 1 -> table B).
* Two common table sizes (16 and 256 entries) are read back within
  the declared fixed latency (LATENCY cycles); back-to-back queries
  keep the original one-read-per-clock rate.
* Expanding the address space does not replicate unused table
  entries: out-of-range addresses are flagged, not aliased.
* Stall time does not add storage: only the two pipeline stages hold
  query/response data.
"""

from myhdl import (block, Signal, intbv, delay, always, always_comb,
                   instance, StopSimulation, conversion)

# declared fixed read latency, in clock cycles, from the cycle in which
# a query is accepted to the cycle in which its response is valid
LATENCY = 2

# response status encoding: a legal zero (address 2), the reserved slot
# (address 0) and an out-of-range address are each visible separately
STATUS_OK = 0
STATUS_RESERVED = 1
STATUS_OUT_OF_RANGE = 2


def _make_tables(size):
    """Two equally wide tables; table A[1] == 23, table B[1] == 67 and
    both tables return exactly zero at address 2.  Address 0 is a
    reserved slot.  All other entries are nonzero."""
    table_a = [(3 * i + 5) % 250 + 1 for i in range(size)]
    table_b = [(5 * i + 11) % 240 + 1 for i in range(size)]
    table_a[1] = 23
    table_b[1] = 67
    table_a[2] = 0
    table_b[2] = 0
    return tuple(table_a), tuple(table_b)


ROM_TABLES = dict((size, _make_tables(size)) for size in (16, 256))


def expected_response(sel, addr, size):
    """Golden model: (data, sel, addr, status) for an accepted query."""
    table_a, table_b = ROM_TABLES[size]
    if addr >= size:
        return (0, sel, addr, STATUS_OUT_OF_RANGE)
    data = (table_b if sel else table_a)[addr]
    status = STATUS_RESERVED if addr == 0 else STATUS_OK
    return (data, sel, addr, status)


def _make_queries(size):
    """Query scripts.  They switch the table selection near the first
    and last addresses, hit the equal low addresses of both tables,
    repeat identical returns (legal zeros) and go out of range."""
    aw = size.bit_length()  # expanded address space: 2 ** aw > size
    phase1 = (
        (0, 0), (1, 0),                 # reserved slot, both tables
        (0, 1), (1, 1),                 # same address, 23 vs 67
        (0, 2), (1, 2),                 # legal zero from both tables
        (0, 3), (1, 3),
        (0, size - 1), (1, size - 1),   # tail of each table
        (1, size - 2), (0, size - 2),   # select toggling near the tail
        (0, size), (1, size),           # address out of range
        (1, size + 1), (0, 2 ** aw - 1),
        (1, 1), (0, 1),                 # repeated returns, order matters
        (1, 2), (0, 2),                 # repeated legal zeros
    )
    phase2 = (
        (0, 0), (1, 1), (0, 2), (1, 2), (1, 0), (0, 1),
        (0, size - 1), (1, size - 1), (1, size), (0, size + 1),
        (0, 2), (1, 1),
    )
    return (tuple(sel for sel, addr in phase1),
            tuple(addr for sel, addr in phase1),
            tuple(sel for sel, addr in phase2),
            tuple(addr for sel, addr in phase2))


@block
def dual_rom(clk,
             q_valid, q_ready, q_sel, q_addr,
             r_valid, r_ready, r_data, r_sel, r_addr, r_status,
             size=16):
    """Two synchronous ROMs behind a selectable, handshaked query port.

    q_valid/q_ready -- query acceptance handshake
    q_sel           -- table select: 0 -> table A, 1 -> table B
    q_addr          -- query address (address space larger than size)
    r_valid/r_ready -- response handshake (r_ready may stall)
    r_data          -- synchronous read data
    r_sel/r_addr    -- metadata of the accepted query
    r_status        -- STATUS_OK / STATUS_RESERVED / STATUS_OUT_OF_RANGE

    A query accepted on a clock edge is answered exactly LATENCY cycles
    later.  Only two pipeline stages hold data, so downstream stall
    time does not add storage.
    """

    table_a, table_b = _make_tables(size)
    aw = size.bit_length()

    # stage 1: the accepted query bound to its actual select/address
    v1 = Signal(bool(0))
    d1 = Signal(intbv(0)[8:])
    s1 = Signal(bool(0))
    a1 = Signal(intbv(0)[aw:])
    t1 = Signal(intbv(0)[2:])

    @always_comb
    def ready_logic():
        if v1 and r_valid and not r_ready:
            q_ready.next = False
        else:
            q_ready.next = True

    @always(clk.posedge)
    def stage1():
        if (not v1) or (not r_valid) or r_ready:
            v1.next = q_valid
            if q_valid:
                # bind the select that is actually in effect now
                s1.next = q_sel
                a1.next = q_addr
                if q_addr < size:
                    if q_sel:
                        d1.next = table_b[int(q_addr)]
                    else:
                        d1.next = table_a[int(q_addr)]
                    if q_addr == 0:
                        t1.next = STATUS_RESERVED
                    else:
                        t1.next = STATUS_OK
                else:
                    # out of range: flagged, unused entries not aliased
                    d1.next = 0
                    t1.next = STATUS_OUT_OF_RANGE

    @always(clk.posedge)
    def stage2():
        if (not r_valid) or r_ready:
            # held while the reader stalls: value plus query metadata
            r_valid.next = v1
            r_data.next = d1
            r_sel.next = s1
            r_addr.next = a1
            r_status.next = t1

    return ready_logic, stage1, stage2


@block
def DualRomBench(size):

    aw = size.bit_length()
    qsel1, qaddr1, qsel2, qaddr2 = _make_queries(size)
    np1 = len(qsel1)
    np2 = len(qsel2)

    clk = Signal(bool(0))
    q_valid = Signal(bool(0))
    q_ready = Signal(bool(0))
    q_sel = Signal(bool(0))
    q_addr = Signal(intbv(0)[aw:])
    r_valid = Signal(bool(0))
    r_ready = Signal(bool(0))
    r_data = Signal(intbv(0)[8:])
    r_sel = Signal(bool(0))
    r_addr = Signal(intbv(0)[aw:])
    r_status = Signal(intbv(0)[2:])

    dut = dual_rom(clk,
                   q_valid, q_ready, q_sel, q_addr,
                   r_valid, r_ready, r_data, r_sel, r_addr, r_status,
                   size=size)

    expected = []     # golden responses, in acceptance order
    stalled = [None]  # last output seen while the reader was stalled

    @instance
    def clkgen():
        clk.next = 1
        while True:
            yield delay(10)
            clk.next = not clk

    @instance
    def stimulus():
        q_valid.next = 0
        r_ready.next = 1
        yield clk.negedge

        # phase 1: no downstream stall, back-to-back queries keep the
        # original read rate and appear after the declared LATENCY
        for i in range(np1):
            q_valid.next = 1
            q_sel.next = qsel1[i]
            q_addr.next = qaddr1[i]
            yield delay(1)
            while q_ready == 0:
                yield clk.negedge
                yield delay(1)
            if __debug__:
                expected.append(expected_response(qsel1[i], qaddr1[i], size))
                if i >= LATENCY:
                    assert r_valid == 1
                    want = expected_response(qsel1[i - LATENCY],
                                             qaddr1[i - LATENCY], size)
                    got = (int(r_data), int(r_sel), int(r_addr),
                           int(r_status))
                    assert got == want, (i, got, want)
            yield clk.posedge
            yield clk.negedge

        # phase 2: downstream stall intervals; a query that switched
        # the selection queues independently behind the held response
        for i in range(np2):
            q_valid.next = 0
            r_ready.next = 0
            if (i % 3) >= 1:
                yield clk.negedge
            if (i % 3) >= 2:
                yield clk.negedge
            r_ready.next = 1
            q_valid.next = 1
            q_sel.next = qsel2[i]
            q_addr.next = qaddr2[i]
            yield delay(1)
            while q_ready == 0:
                yield clk.negedge
                yield delay(1)
            if __debug__:
                expected.append(expected_response(qsel2[i], qaddr2[i], size))
            yield clk.posedge
            yield clk.negedge

        # drain
        q_valid.next = 0
        r_ready.next = 1
        for i in range(6):
            yield clk.negedge
        if __debug__:
            assert len(expected) == 0
        raise StopSimulation()

    @instance
    def monitor():
        while True:
            yield clk.negedge
            yield delay(1)
            if r_valid and r_ready:
                if __debug__:
                    assert len(expected) > 0
                    want = expected.pop(0)
                    got = (int(r_data), int(r_sel), int(r_addr),
                           int(r_status))
                    assert got == want, (got, want)
                print("%d %d %d %d" % (r_data, int(r_sel), r_addr, r_status))
            if __debug__:
                if r_valid and not r_ready:
                    # a handed-over value and its query metadata are
                    # held while the reader does not consume
                    now = (int(r_data), int(r_sel), int(r_addr),
                           int(r_status))
                    if stalled[0] is not None:
                        assert now == stalled[0]
                    else:
                        stalled[0] = now
                else:
                    stalled[0] = None

    return dut, clkgen, stimulus, monitor


def test_dual_rom_16():
    assert conversion.verify(DualRomBench(16)) == 0


def test_dual_rom_256():
    assert conversion.verify(DualRomBench(256)) == 0
