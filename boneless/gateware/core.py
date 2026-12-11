from amaranth import *
from amaranth.lib import enum, data, wiring, memory
from amaranth.lib.wiring import In, Out

from .decoder import InstructionDecoder
from .alsru import ALSRU


__all__ = ["ProgramCounter", "CondSelector", "ConditionTracker", "ConditionView",
           "ShiftSequencer", "BusArbiter", "CoreFSM"]


class FlagsLayout(data.StructLayout):
    def __init__(self):
        super().__init__({"z": 1, "s": 1, "c": 1, "v": 1})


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


class ConditionTracker(wiring.Component):
    """Condition-flag retirement and in-flight tracking.

    The ALSRU always presents a fresh combination of ``z``, ``s``, ``c`` and
    ``v`` for whatever its inputs happen to be this cycle.  Two different
    computations may produce the same data word -- e.g. ``0+0`` and
    ``255+1`` (modulo 2**n) both leave a zero in the destination -- while
    carrying different condition state (no carry vs. carry).  A debug port
    that merely watched the ALSRU output could not tell which condition
    state is architecturally visible, and, on a processor that can stall or
    retire (flush) instructions, could even expose state of a computation
    that never completed.

    This component keeps the condition state that is actually visible to a
    branch together with a bounded history of the condition state still in
    flight.  Every candidate condition is presented together with a write
    strobe; the meaning of a cycle is then one of three architecturally
    distinct cases:

    * **flag-retaining, legal operation** (``i_valid`` low): the operation
      completes but does not own the condition flags (e.g. a load or a
      move).  The visible flags are held verbatim;
    * **flag-writing operation** (``i_valid`` high, ``i_cancel`` low): the
      operation completes and owns the flags.  Writing the very same values
      is still an update: the debug history records it as a distinct event;
    * **canceled operation** (``i_cancel`` high): the operation was flushed
      and never retired.  Its candidate state is dropped and must never
      alter either the visible flags or the history.

    While the downstream side is stalled (``i_stall`` high) the newest
    visible state is held: an in-flight equal-valued computation cannot
    change the branch direction early, and the history cannot grow beyond
    the in-flight capacity (two entries).  After the stall is released, the
    first legal flag-writing operation is again handled purely by its own
    operation rules.  Every retired condition becomes queryable through
    :py:attr:`o_flags` no more than two enabled clock edges after it was
    committed.
    """

    # At most two condition states are ever in flight at the same time.
    depth = 2

    def __init__(self, depth=None):
        depth = self.depth if depth is None else depth
        if depth < 1:
            raise ValueError("ConditionTracker depth must be at least 1")
        self.depth = depth
        flags_layout = FlagsLayout()

        super().__init__({
            # Candidate condition state computed this cycle.
            "i_flags":  In(flags_layout),
            # The candidate belongs to an operation that completes this cycle.
            "i_valid":  In(1),
            # The completed operation is flushed; its candidate is discarded.
            "i_cancel": In(1),
            # Downstream back-pressure: freeze retirement and the history.
            "i_stall":  In(1),

            # The most recently *retired* condition state, i.e. the state a
            # branch issued now must consume.
            "o_flags":  Out(flags_layout),
            # Number of condition states retained in the debug history, from
            # 0 (empty) to ``depth`` (full).  Bounded by in-flight capacity;
            # it never grows with the number of cycles executed.
            "o_level":  Out(range(depth + 1)),
            # Retained history, newest at entry 0; entries below ``o_level``
            # are valid and the oldest valid entry sits at ``o_level - 1``.
            "o_history": Out(flags_layout).array(depth),
            # A retired condition-writing event occurred this clock edge.
            "o_update": Out(1),
        })

    def elaborate(self, platform):
        m = Module()

        r_flags = Signal(FlagsLayout())
        r_level = Signal(range(self.depth + 1))
        r_queue = [Signal(FlagsLayout(), name=f"r_entry_{index}")
                   for index in range(self.depth)]

        write = self.i_valid & ~self.i_cancel & ~self.i_stall

        with m.If(write):
            m.d.sync += r_flags.eq(self.i_flags)
        m.d.comb += self.o_flags.eq(r_flags)
        m.d.comb += self.o_update.eq(write)

        # Bounded shift-register history, newest at the head (entry 0).  On
        # every retirement the newly committed state enters the head and every
        # retained entry shifts one slot toward the tail; the oldest entry is
        # dropped once the in-flight capacity is exhausted.  The head is fed
        # from the candidate itself, so the first retirement does not pick up
        # reset state.  Stalls and flushes never move the register, so its
        # depth -- and only its depth -- bounds the retained history.
        with m.If(write):
            m.d.sync += r_queue[0].eq(self.i_flags)
            for index in range(1, self.depth):
                m.d.sync += r_queue[index].eq(r_queue[index - 1])
            with m.If(r_level < self.depth):
                m.d.sync += r_level.eq(r_level + 1)

        for index, entry in enumerate(r_queue):
            m.d.comb += self.o_history[index].eq(entry)
        m.d.comb += self.o_level.eq(r_level)

        return m


class ConditionView(wiring.Component):
    """Evaluate a branch condition against only retired condition state.

    This wraps :class:`CondSelector` so that the condition decision is made
    from the flags exposed by a :class:`ConditionTracker` rather than from
    the ALSRU's instantaneous, possibly uncommitted, output.  The condition
    encodings and the truth table are exactly those of :class:`CondSelector`,
    preserving the architectural definitions of zero, sign, carry and
    overflow for sequential execution.
    """

    Cond = InstructionDecoder.Cond

    def __init__(self):
        super().__init__({
            "i_flags": In(FlagsLayout()),
            "c_cond":  In(self.Cond),
            "o_flag":  Out(1),
        })
        self.m_selector = CondSelector()

    def elaborate(self, platform):
        m = Module()
        m.submodules.selector = selector = self.m_selector
        m.d.comb += [
            selector.i_f.eq(self.i_flags),
            selector.c_cond.eq(self.c_cond),
            self.o_flag.eq(selector.o_flag),
        ]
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


class BusArbiter(wiring.Component):
    class Dir(enum.Enum, shape=1):
        LD  = 0b0
        ST  = 0b1

    Addr = InstructionDecoder.Addr

    def __init__(self):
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
        })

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

            # Debug condition-state retirement interface.  ``o_cond_flags`` is
            # the most recently retired condition state (the only state a
            # branch may observe); ``o_cond_level``/``o_cond_history`` give the
            # bounded in-flight history and ``o_cond_update`` strobes every
            # actual flag-writing retirement, including ones that rewrite the
            # same values.  ``i_stall`` freezes retirement/history for debug
            # back-pressure and ``i_cancel`` discards the candidate of a flush.
            "o_cond_flags":   Out(data.StructLayout({"z": 1, "s": 1, "c": 1, "v": 1})),
            "o_cond_history": Out(data.StructLayout({"z": 1, "s": 1, "c": 1, "v": 1})
                                  ).array(ConditionTracker.depth),
            "o_cond_level":   Out(range(ConditionTracker.depth + 1)),
            "o_cond_update":  Out(1),
            "i_stall":        In(1),
            "i_cancel":       In(1),
        })

        self.m_pc    = ProgramCounter(reset_pc)
        self.m_dec   = InstructionDecoder()
        self.m_csel  = CondSelector()
        self.m_arb   = BusArbiter()
        self.m_alsru = ALSRU(width=16)
        self.m_shift = ShiftSequencer()
        self.m_cond  = ConditionTracker()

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

        # Debug condition-state retirement.  The tracker is driven strictly
        # from the actual retirement point: an instruction owns the condition
        # flags only when it reaches EXECUTE, completes that cycle and belongs
        # to an ALU class.  A flush (``i_cancel``) drops the candidate, a
        # flag-retaining instruction presents no candidate, and a flag-writing
        # instruction that recomputes the same values still produces an
        # explicit update event.  The branch path above keeps using the
        # architectural ``r_f`` register, so ordinary instruction timing is
        # unchanged.
        m.submodules.cond = m_cond = self.m_cond
        s_cond_write = Signal()
        s_execute = Signal()
        # Only the ALU classes actually own the result flags: logic (opcode
        # prefix 0000), arithmetic (0001) and shifts (0010).  Decode the
        # latched, retiring instruction directly so that flag-retaining legal
        # operations such as NOP/J/LD -- whose decoder controls carry harmless
        # defaults -- are never mistaken for flag writers, and skipped
        # instructions, which never reach EXECUTE, are never observed at all.
        s_alu_class = Signal()
        m.d.comb += s_alu_class.eq(self.r_insn[13:16] == 0)
        with m.If(self.o_done & s_execute & s_alu_class):
            m.d.comb += [
                s_cond_write.eq(1),
                m_cond.i_flags.z.eq(m_alsru.o_z),
                m_cond.i_flags.s.eq(m_alsru.o_s),
                m_cond.i_flags.c.eq(m_alsru.o_c),
                m_cond.i_flags.v.eq(m_alsru.o_v),
            ]
        m.d.comb += [
            m_cond.i_valid.eq(s_cond_write),
            m_cond.i_cancel.eq(self.i_cancel),
            m_cond.i_stall.eq(self.i_stall),
            self.o_cond_flags.eq(m_cond.o_flags),
            self.o_cond_level.eq(m_cond.o_level),
            self.o_cond_update.eq(m_cond.o_update),
        ]
        for index in range(ConditionTracker.depth):
            m.d.comb += self.o_cond_history[index].eq(m_cond.o_history[index])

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
                # Skipped instructions (EXTI and the default encoding) never
                # reach this state, so anything retiring here is a real,
                # architecturally accepted operation.
                m.d.comb += s_execute.eq(1)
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
