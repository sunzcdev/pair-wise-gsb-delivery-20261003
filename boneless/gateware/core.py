from amaranth import *
from amaranth.lib import enum, data, wiring, memory
from amaranth.lib.wiring import In, Out

from .decoder import InstructionDecoder
from .alsru import ALSRU


__all__ = [
    "ProgramCounter", "CondSelector", "ShiftSequencer",
    "ReadReturnTracker", "BusArbiter", "CoreFSM",
]


class ProgramCounter(wiring.Component):
    def __init__(self, reset):
        super().__init__({
            "i_addr": In(16),
            "r_addr": Out(16, init=reset),

            "c_set":  In(1),
            "c_inc":  In(1),
        })

    def elaborate(self, platform):
        m = Module()

        with m.If(self.c_set):
            m.d.sync += self.r_addr.eq(self.i_addr)
        with m.Elif(self.c_inc):
            m.d.sync += self.r_addr.eq(self.r_addr + 1)

        return m


class CondSelector(wiring.Component):
    Cond = InstructionDecoder.Cond

    def __init__(self):
        super().__init__({
            "i_f":    In(data.StructLayout({"z": 1, "s": 1, "c": 1, "v": 1})),
            "c_cond": In(self.Cond),
            "o_flag": Out(1),
        })

    def elaborate(self, platform):
        m = Module()

        with m.Switch(self.c_cond):
            with m.Case(self.Cond.Z):
                m.d.comb += self.o_flag.eq(self.i_f.z)
            with m.Case(self.Cond.S):
                m.d.comb += self.o_flag.eq(self.i_f.s)
            with m.Case(self.Cond.C):
                m.d.comb += self.o_flag.eq(self.i_f.c)
            with m.Case(self.Cond.V):
                m.d.comb += self.o_flag.eq(self.i_f.v)
            with m.Case(self.Cond.nCoZ):
                m.d.comb += self.o_flag.eq(~self.i_f.c | self.i_f.z)
            with m.Case(self.Cond.SxV):
                m.d.comb += self.o_flag.eq( self.i_f.s ^ self.i_f.v)
            with m.Case(self.Cond.SxVoZ):
                m.d.comb += self.o_flag.eq((self.i_f.s ^ self.i_f.v) | self.i_f.z)
            with m.Case(self.Cond.A):
                m.d.comb += self.o_flag.eq(1)

        return m


class ShiftSequencer(wiring.Component):
    def __init__(self, width=4):
        super().__init__({
            "i_shamt": In(width),
            "o_done":  Out(1),

            "c_en":    In(1),
            "c_load":  In(1),

            "r_shamt": Out(width),
        })

    def elaborate(self, platform):
        m = Module()

        s_next = Signal.like(self.r_shamt)
        with m.If(self.c_load):
            m.d.comb += s_next.eq(self.i_shamt)
        with m.Else():
            m.d.comb += s_next.eq(self.r_shamt - 1)

        with m.If(self.c_en):
            m.d.comb += self.o_done.eq(s_next == 0)
            m.d.sync += self.r_shamt.eq(s_next)

        return m


class ReadReturnTracker(wiring.Component):
    """Bounded identity tracker for two independent read-return sources.

    The original :class:`BusArbiter` selected ``i_mem_data`` or
    ``i_ext_data`` with a registered source bit and returned the selected
    word combinationally.  Consequently a delayed external word, a later
    change of the local memory input, or a second request returning the same
    value could not be attributed to the request that was actually admitted.

    This tracker records one immutable transaction per admitted read.  A
    transaction keeps its source, address and unique identifier until its
    response is received; completed records are placed in completion order in
    a small ready queue and remain at ``o_data`` until the consumer asserts
    ``i_take``.  The two sources may complete independently: a local response
    can be published and consumed while an external transaction is still
    pending.  The table and ready queue have fixed depth, so running for more
    cycles only updates counters and event strobes.
    """

    MEM = 0
    EXT = 1

    def __init__(self, *, depth=4, id_bits=8, addr_bits=16,
                 data_bits=16, count_bits=16):
        if depth < 1:
            raise ValueError("ReadReturnTracker depth must be at least 1")
        if not 1 <= id_bits <= 16 or not 1 <= addr_bits <= 32 or not 1 <= data_bits <= 32:
            raise ValueError("transaction field widths must be positive")
        if count_bits < 1:
            raise ValueError("count width must be positive")

        self.depth = depth
        self.id_bits = id_bits
        self.addr_bits = addr_bits
        self.data_bits = data_bits
        self.count_bits = count_bits

        super().__init__({
            # Request ingress.  i_req_valid is the actual read grant cycle.
            "i_req_valid":  In(1),
            "o_req_ready":  Out(1),
            "i_req_source": In(1),  # ReadReturnTracker.MEM / EXT
            "i_req_addr":   In(addr_bits),
            "i_cancel":     In(1),  # cancel this not-yet-admitted candidate

            # Independent response strobes and data from the two read ports.
            "i_mem_response": In(1),
            "i_ext_response": In(1),
            "i_mem_data":     In(data_bits),
            "i_ext_data":     In(data_bits),

            # Consumer handshake for the completed record at the head.
            "i_take": In(1),

            # Stable published result and its identity.
            "o_valid":  Out(1),
            "o_data":   Out(data_bits),
            "o_source": Out(1),
            "o_id":     Out(id_bits),
            "o_addr":   Out(addr_bits),

            # One-cycle event strobes, available after the qualifying edge.
            "o_sent":          Out(1),
            "o_mem_sent":      Out(1),
            "o_ext_sent":      Out(1),
            "o_response":      Out(1),
            "o_mem_response":  Out(1),
            "o_ext_response":  Out(1),
            "o_taken":         Out(1),
            "o_cancelled":     Out(1),
            "o_stray":         Out(1),
            "o_mem_stray":     Out(1),
            "o_ext_stray":     Out(1),

            # Finite occupancy and monotonic (small-test) observability.
            "o_level":        Out(range(depth + 1)),
            "o_inflight":     Out(range(depth + 1)),
            "o_sent_count":  Out(count_bits),
            "o_mem_sent_count": Out(count_bits),
            "o_ext_sent_count": Out(count_bits),
            "o_response_count": Out(count_bits),
            "o_mem_response_count": Out(count_bits),
            "o_ext_response_count": Out(count_bits),
            "o_take_count":  Out(count_bits),
            "o_mem_take_count": Out(count_bits),
            "o_ext_take_count": Out(count_bits),
            "o_cancel_count": Out(count_bits),
            "o_stray_count":  Out(count_bits),
            "o_mem_stray_count": Out(count_bits),
            "o_ext_stray_count": Out(count_bits),
        })

    def elaborate(self, platform):
        m = Module()

        slot_valid  = Array(Signal(name=f"r_slot_valid_{i}") for i in range(self.depth))
        slot_ready  = Array(Signal(name=f"r_slot_ready_{i}") for i in range(self.depth))
        slot_source = Array(Signal(1, name=f"r_slot_source_{i}") for i in range(self.depth))
        slot_id     = Array(Signal(self.id_bits, name=f"r_slot_id_{i}") for i in range(self.depth))
        slot_addr   = Array(Signal(self.addr_bits, name=f"r_slot_addr_{i}") for i in range(self.depth))
        slot_data   = Array(Signal(self.data_bits, name=f"r_slot_data_{i}") for i in range(self.depth))
        slot_born   = Array(Signal(self.count_bits, name=f"r_slot_born_{i}")
                            for i in range(self.depth))

        # Completion-order queue containing slot indices.
        ready_q     = Array(Signal(range(self.depth), name=f"r_ready_q_{i}")
                            for i in range(self.depth))
        q_head      = Signal(range(self.depth), init=0)
        q_tail      = Signal(range(self.depth), init=0)
        q_level     = Signal(range(self.depth + 1), init=0)

        r_count        = Signal(range(self.depth + 1), init=0)
        r_next_id      = Signal(self.id_bits, init=1)
        r_born_next    = Signal(self.count_bits, init=0)

        r_sent_count        = Signal(self.count_bits, init=0)
        r_mem_sent_count    = Signal(self.count_bits, init=0)
        r_ext_sent_count    = Signal(self.count_bits, init=0)
        r_response_count    = Signal(self.count_bits, init=0)
        r_mem_response_count = Signal(self.count_bits, init=0)
        r_ext_response_count = Signal(self.count_bits, init=0)
        r_take_count        = Signal(self.count_bits, init=0)
        r_mem_take_count    = Signal(self.count_bits, init=0)
        r_ext_take_count    = Signal(self.count_bits, init=0)
        r_cancel_count      = Signal(self.count_bits, init=0)
        r_stray_count       = Signal(self.count_bits, init=0)
        r_mem_stray_count   = Signal(self.count_bits, init=0)
        r_ext_stray_count   = Signal(self.count_bits, init=0)

        m.d.comb += self.o_req_ready.eq(r_count < self.depth)

        s_admit = self.i_req_valid & self.o_req_ready & ~self.i_cancel
        s_cancel_request = self.i_req_valid & self.i_cancel
        s_take = self.i_take & (q_level != 0)
        head_slot = ready_q[q_head]

        # Allocate the lowest-numbered empty slot.  The reversed Mux chain lets
        # a lower slot override a higher candidate.
        alloc_idx = Const(self.depth)
        for i in reversed(range(self.depth)):
            alloc_idx = Mux(~slot_valid[i], i, alloc_idx)

        def oldest_pending(source):
            match = Const(0)
            oldest_born = Const(0)
            found = Const(0)
            for i in range(self.depth):
                pending = (slot_valid[i] & ~slot_ready[i] &
                           (slot_source[i] == source))
                first = pending & ~found
                older = pending & found & (slot_born[i] < oldest_born)
                choose = first | older
                match = Mux(choose, i, match)
                oldest_born = Mux(choose, slot_born[i], oldest_born)
                found = found | pending
            return match, found

        mem_match, mem_pending = oldest_pending(self.MEM)
        ext_match, ext_pending = oldest_pending(self.EXT)
        mem_hit = self.i_mem_response & mem_pending
        ext_hit = self.i_ext_response & ext_pending

        q_tail_after_one = Mux(q_tail == self.depth - 1, 0, q_tail + 1)
        q_tail_after_two = Mux(q_tail_after_one == self.depth - 1,
                               0, q_tail_after_one + 1)
        ext_queue_index = Mux(mem_hit, q_tail_after_one, q_tail)
        push_count = mem_hit + ext_hit
        next_q_tail = Mux(
            mem_hit & ext_hit, q_tail_after_two,
            Mux(mem_hit | ext_hit, q_tail_after_one, q_tail))
        next_q_head = Mux(
            s_take, Mux(q_head == self.depth - 1, 0, q_head + 1), q_head)
        next_q_level = q_level + push_count - s_take
        next_count = r_count + s_admit - s_take

        m.d.comb += [
            self.o_valid.eq(q_level != 0),
            self.o_data.eq(slot_data[head_slot]),
            self.o_source.eq(slot_source[head_slot]),
            self.o_id.eq(slot_id[head_slot]),
            self.o_addr.eq(slot_addr[head_slot]),
            self.o_level.eq(q_level),
            self.o_inflight.eq(r_count),

            self.o_sent_count.eq(r_sent_count),
            self.o_mem_sent_count.eq(r_mem_sent_count),
            self.o_ext_sent_count.eq(r_ext_sent_count),
            self.o_response_count.eq(r_response_count),
            self.o_mem_response_count.eq(r_mem_response_count),
            self.o_ext_response_count.eq(r_ext_response_count),
            self.o_take_count.eq(r_take_count),
            self.o_mem_take_count.eq(r_mem_take_count),
            self.o_ext_take_count.eq(r_ext_take_count),
            self.o_cancel_count.eq(r_cancel_count),
            self.o_stray_count.eq(r_stray_count),
            self.o_mem_stray_count.eq(r_mem_stray_count),
            self.o_ext_stray_count.eq(r_ext_stray_count),
        ]

        # Registered one-cycle event strobes.  The combinational event values
        # are the conditions sampled at the active clock edge.
        m.d.sync += [
            self.o_sent.eq(s_admit),
            self.o_mem_sent.eq(s_admit & (self.i_req_source == self.MEM)),
            self.o_ext_sent.eq(s_admit & (self.i_req_source == self.EXT)),
            self.o_response.eq(mem_hit | ext_hit),
            self.o_mem_response.eq(mem_hit),
            self.o_ext_response.eq(ext_hit),
            self.o_taken.eq(s_take),
            self.o_cancelled.eq(s_cancel_request),
            self.o_stray.eq((self.i_mem_response & ~mem_pending) |
                            (self.i_ext_response & ~ext_pending)),
            self.o_mem_stray.eq(self.i_mem_response & ~mem_pending),
            self.o_ext_stray.eq(self.i_ext_response & ~ext_pending),

            q_head.eq(next_q_head),
            q_tail.eq(next_q_tail),
            q_level.eq(next_q_level),
            r_count.eq(next_count),
            r_response_count.eq(
                r_response_count + mem_hit + ext_hit),
            r_stray_count.eq(
                r_stray_count +
                (self.i_mem_response & ~mem_pending) +
                (self.i_ext_response & ~ext_pending)),
        ]

        with m.If(s_admit):
            m.d.sync += [
                slot_valid[alloc_idx].eq(1),
                slot_ready[alloc_idx].eq(0),
                slot_source[alloc_idx].eq(self.i_req_source),
                slot_id[alloc_idx].eq(r_next_id),
                slot_addr[alloc_idx].eq(self.i_req_addr),
                slot_born[alloc_idx].eq(r_born_next),
                r_next_id.eq(r_next_id + 1),
                r_born_next.eq(r_born_next + 1),
                r_sent_count.eq(r_sent_count + 1),
            ]
            with m.If(self.i_req_source == self.MEM):
                m.d.sync += r_mem_sent_count.eq(r_mem_sent_count + 1)
            with m.Else():
                m.d.sync += r_ext_sent_count.eq(r_ext_sent_count + 1)

        with m.If(s_cancel_request):
            m.d.sync += r_cancel_count.eq(r_cancel_count + 1)

        with m.If(mem_hit):
            m.d.sync += [
                slot_ready[mem_match].eq(1),
                slot_data[mem_match].eq(self.i_mem_data),
                ready_q[q_tail].eq(mem_match),
                r_mem_response_count.eq(r_mem_response_count + 1),
            ]

        with m.If(ext_hit):
            m.d.sync += [
                slot_ready[ext_match].eq(1),
                slot_data[ext_match].eq(self.i_ext_data),
                ready_q[ext_queue_index].eq(ext_match),
                r_ext_response_count.eq(r_ext_response_count + 1),
            ]

        with m.If(self.i_mem_response & ~mem_pending):
            m.d.sync += r_mem_stray_count.eq(r_mem_stray_count + 1)
        with m.If(self.i_ext_response & ~ext_pending):
            m.d.sync += r_ext_stray_count.eq(r_ext_stray_count + 1)

        with m.If(s_take):
            m.d.sync += [
                slot_valid[head_slot].eq(0),
                slot_ready[head_slot].eq(0),
                r_take_count.eq(r_take_count + 1),
            ]
            with m.If(slot_source[head_slot] == self.MEM):
                m.d.sync += r_mem_take_count.eq(r_mem_take_count + 1)
            with m.Else():
                m.d.sync += r_ext_take_count.eq(r_ext_take_count + 1)

        return m


class BusArbiter(wiring.Component):
    class Dir(enum.Enum, shape=1):
        LD  = 0b0
        ST  = 0b1

    Addr = InstructionDecoder.Addr

    def __init__(self, *, read_depth=4, read_id_bits=8):
        super().__init__({
            "i_pc":   In(16),
            "i_w":    In(13),
            "i_ra":   In(3),
            "i_rb":   In(3),
            "i_rsd":  In(3),
            "i_ptr":  In(16),
            "i_data": In(16),
            "o_data": Out(16),

            "c_en":   In(1),
            "c_dir":  In(self.Dir),
            "c_addr": In(self.Addr),
            "c_pc":   In(1),
            "c_xbus": In(1),

            "o_bus_addr": Out(16),

            "i_mem_data": In(16),
            "o_mem_re":   Out(1),
            "o_mem_data": Out(16),
            "o_mem_we":   Out(1),

            "i_ext_data": In(16),
            "o_ext_re":   Out(1),
            "o_ext_data": Out(16),
            "o_ext_we":   Out(1),

            # Transaction-safe read-return observation interface.  The legacy
            # o_data path remains the cycle-accurate source mux used by the
            # original CoreFSM; o_read_* is the identity-preserving return
            # channel for delayed/independent sources and slow consumers.
            "i_read_take":      In(1),
            "i_read_cancel":    In(1),
            "i_mem_response":   In(1),
            "i_ext_response":   In(1),

            "o_read_req_ready":     Out(1),
            "o_read_valid":         Out(1),
            "o_read_data":          Out(16),
            "o_read_source":        Out(1),
            "o_read_id":            Out(read_id_bits),
            "o_read_addr":          Out(16),
            "o_read_sent":          Out(1),
            "o_read_mem_sent":      Out(1),
            "o_read_ext_sent":      Out(1),
            "o_read_response":      Out(1),
            "o_read_mem_response":  Out(1),
            "o_read_ext_response":  Out(1),
            "o_read_taken":         Out(1),
            "o_read_cancelled":     Out(1),
            "o_read_stray":         Out(1),
            "o_read_mem_stray":     Out(1),
            "o_read_ext_stray":     Out(1),
            "o_read_level":         Out(range(read_depth + 1)),
            "o_read_inflight":      Out(range(read_depth + 1)),
            "o_read_sent_count":    Out(16),
            "o_read_mem_sent_count": Out(16),
            "o_read_ext_sent_count": Out(16),
            "o_read_response_count": Out(16),
            "o_read_mem_response_count": Out(16),
            "o_read_ext_response_count": Out(16),
            "o_read_take_count":    Out(16),
            "o_read_mem_take_count": Out(16),
            "o_read_ext_take_count": Out(16),
            "o_read_cancel_count":  Out(16),
            "o_read_stray_count":   Out(16),
            "o_read_mem_stray_count": Out(16),
            "o_read_ext_stray_count": Out(16),
        })

        self.read_depth = read_depth
        self.read_id_bits = read_id_bits
        self.m_read_tracker = ReadReturnTracker(
            depth=read_depth, id_bits=read_id_bits)

    def elaborate(self, platform):
        m = Module()

        with m.Switch(self.c_addr):
            with m.Case(self.Addr.IND):
                m.d.comb += self.o_bus_addr.eq(self.i_ptr)
            with m.Case(self.Addr.RA):
                m.d.comb += self.o_bus_addr.eq(Cat(self.i_ra,  self.i_w))
            with m.Case(self.Addr.RB):
                m.d.comb += self.o_bus_addr.eq(Cat(self.i_rb,  self.i_w))
            with m.Case(self.Addr.RSD):
                m.d.comb += self.o_bus_addr.eq(Cat(self.i_rsd, self.i_w))
        with m.If(self.c_pc):
            m.d.comb += self.o_bus_addr.eq(self.i_pc)

        r_xbus = Signal()
        with m.Switch(self.c_dir):
            with m.Case(self.Dir.LD):
                with m.If(self.c_en):
                    m.d.sync += r_xbus.eq(self.c_xbus)
                with m.If(self.c_xbus):
                    m.d.comb += self.o_ext_re.eq(self.c_en)
                with m.Else():
                    m.d.comb += self.o_mem_re.eq(self.c_en)
            with m.Case(self.Dir.ST):
                with m.If(self.c_xbus):
                    m.d.comb += self.o_ext_we.eq(self.c_en)
                with m.Else():
                    m.d.comb += self.o_mem_we.eq(self.c_en)

        m.d.comb += self.o_mem_data.eq(self.i_data)
        m.d.comb += self.o_ext_data.eq(self.i_data)
        m.d.comb += self.o_data.eq(Mux(r_xbus, self.i_ext_data, self.i_mem_data))

        # The transaction tracker observes real data-read grants.  Instruction
        # fetches use c_pc and the same address mux, but are not read-return
        # transactions for the two data sources.
        m.submodules.read_tracker = rt = self.m_read_tracker
        s_data_read = (self.c_en &
                        (self.c_dir == self.Dir.LD) &
                        ~self.c_pc)
        m.d.comb += [
            rt.i_req_valid.eq(s_data_read),
            rt.i_req_source.eq(self.c_xbus),
            rt.i_req_addr.eq(self.o_bus_addr),
            rt.i_cancel.eq(self.i_read_cancel),
            rt.i_mem_response.eq(self.i_mem_response),
            rt.i_ext_response.eq(self.i_ext_response),
            rt.i_mem_data.eq(self.i_mem_data),
            rt.i_ext_data.eq(self.i_ext_data),
            rt.i_take.eq(self.i_read_take),

            self.o_read_req_ready.eq(rt.o_req_ready),
            self.o_read_valid.eq(rt.o_valid),
            self.o_read_data.eq(rt.o_data),
            self.o_read_source.eq(rt.o_source),
            self.o_read_id.eq(rt.o_id),
            self.o_read_addr.eq(rt.o_addr),

            self.o_read_sent.eq(rt.o_sent),
            self.o_read_mem_sent.eq(rt.o_mem_sent),
            self.o_read_ext_sent.eq(rt.o_ext_sent),
            self.o_read_response.eq(rt.o_response),
            self.o_read_mem_response.eq(rt.o_mem_response),
            self.o_read_ext_response.eq(rt.o_ext_response),
            self.o_read_taken.eq(rt.o_taken),
            self.o_read_cancelled.eq(rt.o_cancelled),
            self.o_read_stray.eq(rt.o_stray),
            self.o_read_mem_stray.eq(rt.o_mem_stray),
            self.o_read_ext_stray.eq(rt.o_ext_stray),
            self.o_read_level.eq(rt.o_level),
            self.o_read_inflight.eq(rt.o_inflight),

            self.o_read_sent_count.eq(rt.o_sent_count),
            self.o_read_mem_sent_count.eq(rt.o_mem_sent_count),
            self.o_read_ext_sent_count.eq(rt.o_ext_sent_count),
            self.o_read_response_count.eq(rt.o_response_count),
            self.o_read_mem_response_count.eq(rt.o_mem_response_count),
            self.o_read_ext_response_count.eq(rt.o_ext_response_count),
            self.o_read_take_count.eq(rt.o_take_count),
            self.o_read_mem_take_count.eq(rt.o_mem_take_count),
            self.o_read_ext_take_count.eq(rt.o_ext_take_count),
            self.o_read_cancel_count.eq(rt.o_cancel_count),
            self.o_read_stray_count.eq(rt.o_stray_count),
            self.o_read_mem_stray_count.eq(rt.o_mem_stray_count),
            self.o_read_ext_stray_count.eq(rt.o_ext_stray_count),
        ]

        return m


class CoreFSM(wiring.Component):
    def __init__(self, reset_pc=0, reset_w=0xffff, mem_data=None):
        super().__init__({
            "o_pc":       Out(16),
            "r_w":        Out(13, init=reset_w >> 3),
            "r_f":        Out(data.StructLayout({"z": 1, "s": 1, "c": 1, "v": 1})),

            "r_insn":     Out(16),
            "s_base":     Out(16),
            "s_a":        Out(16),
            "r_a":        Out(16),
            "s_b":        Out(16),

            "r_cycle":    Out(1),
            "o_done":     Out(1),

            "o_bus_addr": Out(16),

            "i_mem_data": In(16),
            "o_mem_re":   Out(1),
            "o_mem_data": Out(16),
            "o_mem_we":   Out(1),

            "i_ext_data": In(16),
            "o_ext_re":   Out(1),
            "o_ext_data": Out(16),
            "o_ext_we":   Out(1),
        })

        self.m_pc    = ProgramCounter(reset_pc)
        self.m_dec   = InstructionDecoder()
        self.m_csel  = CondSelector()
        self.m_arb   = BusArbiter()
        self.m_alsru = ALSRU(width=16)
        self.m_shift = ShiftSequencer()

        self.mem_data = mem_data

    def elaborate(self, platform):
        m = Module()

        if self.mem_data is not None:
            m.submodules.mem = mem = memory.Memory(self.mem_data)
            m_memrd = mem.read_port()
            m_memwr = mem.write_port()
            m.d.comb += [
                m_memrd.addr.eq(self.o_bus_addr),
                self.i_mem_data.eq(m_memrd.data),
                m_memrd.en.eq(self.o_mem_re),
                m_memwr.addr.eq(self.o_bus_addr),
                m_memwr.data.eq(self.o_mem_data),
                m_memwr.en.eq(self.o_mem_we),
            ]

        m.submodules.pc = m_pc = self.m_pc
        m.d.comb += [
            self.o_pc.eq(m_pc.r_addr),
        ]

        m.submodules.dec = m_dec = self.m_dec
        m.d.comb += [
            m_dec.i_pc.eq(m_pc.r_addr),
            m_dec.c_cycle.eq(self.r_cycle),
        ]

        m.submodules.csel = m_csel = self.m_csel
        m.d.comb += [
            m_csel.i_f.eq(self.r_f),
            m_csel.c_cond.eq(m_dec.o_cond),
        ]

        m.submodules.arb = m_arb = self.m_arb
        m.d.comb += [
            self.o_bus_addr.eq(self.m_arb.o_bus_addr),

            self.m_arb.i_mem_data.eq(self.i_mem_data),
            self.o_mem_re.eq(self.m_arb.o_mem_re),
            self.o_mem_data.eq(self.m_arb.o_mem_data),
            self.o_mem_we.eq(self.m_arb.o_mem_we),

            self.m_arb.i_ext_data.eq(self.i_ext_data),
            self.o_ext_re.eq(self.m_arb.o_ext_re),
            self.o_ext_data.eq(self.m_arb.o_ext_data),
            self.o_ext_we.eq(self.m_arb.o_ext_we),

            m_arb.i_pc .eq(m_pc.r_addr),
            m_arb.i_w  .eq(self.r_w),
            m_arb.i_ra .eq(m_dec.o_ra),
            m_arb.i_rb .eq(m_dec.o_rb),
            m_arb.i_rsd.eq(m_dec.o_rsd),
            m_arb.i_ptr.eq(self.s_base + m_dec.o_imm16),
        ]

        m.submodules.alsru = m_alsru = self.m_alsru
        m.d.comb += [
            m_alsru.c_op.eq(m_dec.o_op),
            m_alsru.c_dir.eq(m_dec.o_dir),
            m_alsru.i_a.eq(self.r_a),
            m_alsru.i_b.eq(self.s_b),
            m_pc.i_addr.eq(m_alsru.o_o),
            m_arb.i_data.eq(m_alsru.o_o),
        ]
        with m.If(m_dec.o_jcc):
            assert (m_alsru.Op.A.value | m_alsru.Op.ApB.value) == m_alsru.Op.ApB.value
            with m.If(m_dec.o_flag == m_csel.o_flag):
                m.d.comb += m_alsru.c_op.eq(m_dec.o_op | m_alsru.Op.ApB)
        with m.Switch(m_dec.o_ci):
            with m.Case(m_dec.CI.ZERO):
                m.d.comb += m_alsru.i_c.eq(0)
            with m.Case(m_dec.CI.ONE):
                m.d.comb += m_alsru.i_c.eq(1)
            with m.Case(m_dec.CI.FLAG):
                m.d.comb += m_alsru.i_c.eq(self.r_f.c)
        with m.Switch(m_dec.o_si):
            with m.Case(m_dec.SI.ZERO):
                m.d.comb += m_alsru.i_h.eq(0)
            with m.Case(m_dec.SI.MSB):
                m.d.comb += m_alsru.i_h.eq(m_alsru.r_o[-1])

        m.submodules.shift = m_shift = self.m_shift
        m.d.comb += [
            m_shift.i_shamt.eq(self.s_b),
        ]

        dec_ld_a = m_dec.LdAStruct(m_dec.o_ld_a)
        with m.Switch(dec_ld_a.mux):
            with m.Case(m_dec.OpAMux.ZERO):
                m.d.comb += self.s_a.eq(0)
            with m.Case(m_dec.OpAMux.PCp1):
                m.d.comb += self.s_a.eq(m_pc.r_addr)
            with m.Case(m_dec.OpAMux.W):
                m.d.comb += self.s_a.eq(self.r_w << 3)
            with m.Case(m_dec.OpAMux.PTR):
                m.d.comb += self.s_a.eq(m_arb.o_data)
        m.d.sync += self.r_a.eq(self.s_a)

        dec_ld_b = m_dec.LdBStruct(m_dec.o_ld_b)
        with m.Switch(dec_ld_b.mux):
            with m.Case(m_dec.OpBMux.IMM):
                m.d.comb += self.s_b.eq(m_dec.o_imm16)
            with m.Case(m_dec.OpBMux.PTR):
                m.d.comb += self.s_b.eq(m_arb.o_data)

        dec_st_r = m_dec.StRStruct(m_dec.o_st_r)

        with m.FSM():
            m.d.comb += m_dec.i_insn.eq(self.r_insn)
            m.d.comb += self.s_base.eq(self.r_a)

            with m.State("FETCH"):
                m.d.comb += m_pc.c_inc.eq(1)
                m.d.comb += m_dec.c_fetch.eq(1)
                m.d.comb += m_arb.c_pc.eq(1)
                m.d.comb += m_arb.c_en.eq(1)
                m.next = "LOAD-A"

            with m.State("LOAD-A"):
                m.d.sync += self.r_insn.eq(m_arb.o_data)
                m.d.comb += m_dec.i_insn.eq(m_arb.o_data)
                m.d.comb += m_arb.c_addr.eq(dec_ld_a.addr)
                with m.Switch(dec_ld_a.mux):
                    with m.Case(m_dec.OpAMux.PTR):
                        m.d.comb += m_arb.c_en.eq(1)
                with m.If(m_dec.o_skip):
                    # fetch the next instruction now if this one is skipped
                    # (for now, only EXTI count as skipped)
                    m.d.comb += m_pc.c_inc.eq(1)
                    m.d.comb += m_dec.c_fetch.eq(1)
                    m.d.comb += m_arb.c_pc.eq(1)
                    m.d.comb += m_arb.c_en.eq(1)
                    m.next = "LOAD-A"
                with m.Else():
                    m.next = "LOAD-B"

            with m.State("LOAD-B"):
                m.d.comb += self.s_base.eq(self.s_a)
                m.d.comb += m_arb.c_addr.eq(dec_ld_b.addr)
                with m.Switch(dec_ld_b.addr):
                    with m.Case(m_arb.Addr.IND):
                        m.d.comb += m_arb.c_xbus.eq(m_dec.o_xbus)
                with m.Switch(dec_ld_b.mux):
                    with m.Case(m_dec.OpBMux.PTR):
                        m.d.comb += m_arb.c_en.eq(1)
                m.next = "EXECUTE"

            with m.State("EXECUTE"):
                m.d.comb += m_arb.c_dir.eq(m_arb.Dir.ST)
                m.d.comb += m_arb.c_addr.eq(dec_st_r.addr)
                with m.Switch(dec_st_r.addr):
                    with m.Case(m_arb.Addr.IND):
                        m.d.comb += m_arb.c_xbus.eq(m_dec.o_xbus)
                with m.Switch(dec_st_r.mux):
                    with m.Case(m_dec.OpRMux.PTR):
                        m.d.comb += m_arb.c_en.eq(1)
                with m.If(m_dec.o_st_f.zs):
                    m.d.sync += self.r_f.z.eq(m_alsru.o_z)
                    m.d.sync += self.r_f.s.eq(m_alsru.o_s)
                with m.If(m_dec.o_st_f.cv):
                    m.d.sync += self.r_f.c.eq(m_alsru.o_c)
                    m.d.sync += self.r_f.v.eq(m_alsru.o_v)
                with m.If(m_dec.o_st_w):
                    m.d.sync += self.r_w.eq(m_alsru.o_o >> 3)
                with m.If(m_dec.o_shift):
                    m.d.comb += m_shift.c_en.eq(1)
                    m.d.comb += m_shift.c_load.eq(self.r_cycle == 0)
                    m.d.comb += self.o_done.eq(m_shift.o_done)
                with m.Elif(m_dec.o_multi):
                    m.d.comb += self.o_done.eq(self.r_cycle == 1)
                with m.Else():
                    m.d.comb += self.o_done.eq(1)
                with m.If(self.o_done):
                    m.d.comb += m_pc.c_set.eq(m_dec.o_st_pc)
                    m.d.sync += self.r_cycle.eq(0)
                    m.next = "FETCH"
                with m.Else():
                    m.d.sync += self.r_cycle.eq(1)

        return m

# -------------------------------------------------------------------------------------------------

import argparse
from amaranth import cli


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("type", choices=[
        "cond-selector", "bus-arbiter",
        "core-fsm", "core-fsm+memory"
    ])
    cli.main_parser(parser)

    args = parser.parse_args()

    if args.type == "cond-selector":
        dut = CondSelector()
        ports = (
            dut.i_f.z, dut.i_f.s, dut.i_f.c, dut.i_f.v,
            dut.c_cond,
            dut.o_flag
        )

    if args.type == "bus-arbiter":
        dut = BusArbiter()
        ports = (
            dut.i_pc, dut.i_w, dut.i_ra, dut.i_rb, dut.i_rsd, dut.i_ptr,
            dut.i_data, dut.o_data,
            dut.c_op.addr, dut.c_op.reg, dut.c_op.op,
            dut.o_bus_addr,
            dut.i_mem_data, dut.o_mem_re, dut.o_mem_data, dut.o_mem_we,
            dut.i_ext_data, dut.o_ext_re, dut.o_ext_data, dut.o_ext_we,
        )

    if args.type == "core-fsm":
        dut = CoreFSM()
        ports = (
            dut.o_bus_addr,
            dut.i_mem_data, dut.o_mem_re, dut.o_mem_data, dut.o_mem_we,
            dut.i_ext_data, dut.o_ext_re, dut.o_ext_data, dut.o_ext_we,
        )

    if args.type == "core-fsm+memory":
        memory = memory.Memory(shape=16, depth=256)
        dut = CoreFSM(memory=memory)
        ports = (
            dut.o_bus_addr,
            dut.i_ext_data, dut.o_ext_re, dut.o_ext_data, dut.o_ext_we,
        )

    cli.main_runner(parser, args, dut, ports=ports)
