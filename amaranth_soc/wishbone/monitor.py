from amaranth import *
from amaranth.lib import data, enum, stream, wiring
from amaranth.lib.wiring import In, Out
from amaranth.lib.fifo import SyncFIFO
from amaranth.utils import ceil_log2

from .bus import Interface, Signature, Feature


__all__ = ["MonitorState", "MonitorResponse", "Monitor"]


class MonitorState(enum.Enum, shape=unsigned(3)):
    """State of a single initiator port, as observed by the :class:`Monitor`.

    The monitor distinguishes the reasons for which an initiator port is not making forward
    progress, which cannot be told apart by looking at the Wishbone signals of a single port
    (where both ``CYC`` asserted while waiting for arbitration and ``CYC`` asserted while the
    subordinate is stalling look identical).

    .. py:attribute:: IDLE

       The initiator does not request the bus (``CYC`` is deasserted).

    .. py:attribute:: ARBITRATION

       The initiator requests the bus (``CYC`` is asserted) but has not yet been granted access
       to it. None of its transfers have reached a subordinate.

    .. py:attribute:: STALLED

       The initiator owns the bus and a transfer has been presented to the subordinate
       (``CYC`` and ``STB`` asserted), but the subordinate is not ready to accept it yet
       (``STALL`` asserted, or no ``ACK``/``ERR``/``RTY`` response on a bus without the
       ``STALL`` feature).

    .. py:attribute:: RESPONSE

       The initiator owns the bus and its transfer has been accepted by the subordinate; the
       monitor is waiting for the bus cycle to terminate (``CYC`` deassertion) or for the next
       transfer of the same bus cycle.

    .. py:attribute:: DONE

       The most recent transfer of the initiator completed with a response during the last clock
       cycle. The port returns to :attr:`IDLE` or :attr:`ARBITRATION` on the next clock cycle.
    """
    IDLE        = 0
    ARBITRATION = 1
    STALLED     = 2
    RESPONSE    = 3
    DONE        = 4


class MonitorResponse(enum.Enum, shape=unsigned(2)):
    """Response with which a monitored transfer terminated."""
    ACK = 0
    ERR = 1
    RTY = 2


def _round_robin_grant(m, *, grant, requests):
    """Combinational round-robin grant update, matching :class:`wishbone.Arbiter`.

    The current owner keeps the bus for as long as it requests it; once it releases the bus,
    ownership is offered to the next requesting port, wrapping around.
    """
    with m.Switch(grant):
        for i in range(len(requests)):
            with m.Case(i):
                for pred in reversed(range(i)):
                    with m.If(requests[pred]):
                        m.d.sync += grant.eq(pred)
                for succ in reversed(range(i + 1, len(requests))):
                    with m.If(requests[succ]):
                        m.d.sync += grant.eq(succ)


class Monitor(wiring.Component):
    """Wishbone bus monitor.

    A non-intrusive monitor for a number of initiator Wishbone buses sharing a single subordinate
    bus through an :class:`Arbiter`. The monitor never drives any of the monitored buses; the
    timing of regular, non-waiting transfers is therefore left completely unchanged.

    For every initiator port the monitor keeps an independent, continuously readable view of what
    the port is actually doing. In particular it distinguishes a port that is waiting for the
    arbiter to grant it the bus from a port whose transfer has already reached a subordinate and is
    being stalled by it, even though both situations look identical on the port's own signals.

    Every completed transfer is also recorded as an event and made available on the :attr:`events`
    stream. Each event pairs the transfer's address, originating port and the timestamps of its
    beginning and end, together with the data and the response, so that two consecutive transfers
    with identical read data are still distinguishable. The monitor does not apply backpressure to
    the monitored buses: if the event FIFO is full because the observer stopped reading, further
    events are dropped and :attr:`overrun` is asserted rather than stalling the bus.

    Parameters
    ----------
    addr_width : :class:`int`
        Address width of the monitored buses. See :class:`Signature`.
    data_width : ``8``, ``16``, ``32`` or ``64``
        Data width of the monitored buses. See :class:`Signature`.
    granularity : ``8``, ``16``, ``32`` or ``64``
        Granularity of the monitored buses. Optional. See :class:`Signature`.
    features : iter(:class:`Feature`)
        Optional signal set of the monitored buses. See :class:`Signature`.
    ports : :class:`int`
        Number of initiator ports to monitor.
    depth : :class:`int`
        Depth of the event FIFO. The amount of diagnostics retained while the observer is not
        reading is bounded by this depth. If unspecified, it defaults to the number of ports, so
        that one completed transfer per port can be retained.
    time_width : :class:`int`
        Width, in bits, of the free-running timestamp counter and of the timestamps recorded in
        each event. Optional, 32 bits by default.

    Attributes
    ----------
    events : :class:`stream.Interface`
        Output stream of completed transfer events. The payload is a structure with the following
        fields:

        ``port``
            Index of the initiator port that performed the transfer.
        ``adr``, ``sel``, ``we``, ``dat_w``, ``dat_r``
            Bus signals captured when the transfer was accepted by the subordinate.
        ``response``: :class:`MonitorResponse`
            Response (``ACK``, ``ERR`` or ``RTY``) with which the transfer terminated.
        ``start_time``, ``end_time``
            Timestamp of the first clock cycle the transfer was presented, and of the clock cycle
            in which it completed.
        ``arbitration_cycles``, ``stall_cycles``
            Number of clock cycles spent waiting for the bus before the transfer was granted, and
            the number of clock cycles the subordinate stalled the transfer after it was granted.
    overrun : Signal(), out
        Sticky flag, asserted when an event had to be dropped because the FIFO was full. Cleared by
        asserting :attr:`clear`.
    clear : Signal(), in
        Clears :attr:`overrun` when asserted.
    timer : Signal(time_width), out
        Free-running counter incremented every clock cycle, used as the time reference.
    port_state : list of Signal(MonitorState)
        Current :class:`MonitorState` of every initiator port.
    port_active : list of Signal()
        Asserted for ports that currently own the bus.
    port_arbitration_cycles : list of Signal(time_width)
        Number of clock cycles the current (or, for :attr:`MonitorState.DONE`, the most recent)
        transfer of each port spent waiting for arbitration.
    port_stall_cycles : list of Signal(time_width)
        Number of clock cycles the current (or most recent) transfer of each port spent stalled by
        the subordinate.
    port_wait_cycles : list of Signal(time_width)
        Total number of clock cycles from the beginning of the current (or most recent) transfer to
        its completion. This is the actual, readable duration of a long wait.
    """
    def __init__(self, *, addr_width, data_width, granularity=None, features=frozenset(),
                 ports, depth=None, time_width=32, grant=None):
        if not isinstance(ports, int) or ports <= 0:
            raise TypeError(f"Number of ports must be a positive integer, not {ports!r}")
        if not isinstance(time_width, int) or time_width <= 0:
            raise TypeError(f"Time width must be a positive integer, not {time_width!r}")
        if depth is None:
            depth = ports
        if not isinstance(depth, int) or depth <= 0:
            raise TypeError(f"FIFO depth must be a positive integer, not {depth!r}")
        if grant is not None and not isinstance(grant, (Signal, Const)):
            raise TypeError(f"Grant signal must be an Amaranth signal or None, not {grant!r}")

        signature = Signature(addr_width=addr_width, data_width=data_width,
                              granularity=granularity, features=features)

        self._ports      = ports
        self._depth      = depth
        self._time_width = time_width
        self._signature  = signature
        self._grant_in   = grant

        event_layout = data.StructLayout({
            "port": unsigned(max(1, ceil_log2(ports))),
            "adr":  unsigned(addr_width),
            "sel":  unsigned(data_width // signature.granularity),
            "we":   unsigned(1),
            "dat_w": unsigned(data_width),
            "dat_r": unsigned(data_width),
            "response": MonitorResponse,
            "start_time": unsigned(time_width),
            "end_time":   unsigned(time_width),
            "arbitration_cycles": unsigned(time_width),
            "stall_cycles":       unsigned(time_width),
        })
        self._event_layout = event_layout

        super().__init__({
            "events":  Out(stream.Signature(event_layout)),
            "overrun": Out(1),
            "clear":   In(1),
            "timer":   Out(time_width),
        })

        # Filled in by :meth:`add`; one slot per monitored initiator port.
        self._intrs = [None] * ports

        # Per-port, continuously readable diagnostic view.
        self.port_state = [
            Signal(MonitorState, name=f"port_{index}_state") for index in range(ports)]
        self.port_active = [
            Signal(name=f"port_{index}_active") for index in range(ports)]
        self.port_arbitration_cycles = [
            Signal(time_width, name=f"port_{index}_arbitration_cycles")
            for index in range(ports)]
        self.port_stall_cycles = [
            Signal(time_width, name=f"port_{index}_stall_cycles") for index in range(ports)]
        self.port_wait_cycles = [
            Signal(time_width, name=f"port_{index}_wait_cycles") for index in range(ports)]
        # Internal per-transfer bookkeeping (also reset when a request is withdrawn).
        self._port_active = [
            Signal(name=f"port_{index}_transfer_active") for index in range(ports)]
        self._port_start = [
            Signal(time_width, name=f"port_{index}_start_time") for index in range(ports)]

    @property
    def signature(self):
        return self._signature

    @property
    def ports(self):
        return self._ports

    @property
    def depth(self):
        return self._depth

    @property
    def time_width(self):
        return self._time_width

    @property
    def event_layout(self):
        return self._event_layout

    def add(self, intr_bus):
        """Attach an initiator bus to the next monitored port.

        The monitor keeps a passive reference to the bus and never drives it. The bus must use the
        same signature as the monitor. The buses are attached in the same order as they are added
        to the :class:`Arbiter`, so that the monitor's round-robin grant tracking matches it.

        Returns
        -------
        :class:`int`
            Index of the port to which the bus was attached.
        """
        if not isinstance(intr_bus, Interface):
            raise TypeError(f"Initiator bus must be an instance of wishbone.Interface, not "
                            f"{intr_bus!r}")
        if intr_bus.signature != self._signature:
            raise ValueError(f"Initiator bus has signature {intr_bus.signature!r}, which is not "
                             f"the same as monitor signature {self._signature!r}")
        try:
            index = self._intrs.index(None)
        except ValueError:
            raise ValueError(f"Monitor already has all {self._ports} ports attached")
        self._intrs[index] = intr_bus
        return index

    def elaborate(self, platform):
        m = Module()

        m.d.sync += self.timer.eq(self.timer + 1)
        # The timestamp label of the clock cycle currently being evaluated. The timer register
        # updates at the end of the cycle, so combinational logic labels the current cycle one
        # count ahead of the register value.
        now = Signal(self._time_width)
        m.d.comb += now.eq(self.timer + 1)

        # Unattached slots never request the bus.
        requests = Cat(Const(0) if intr is None else intr.cyc for intr in self._intrs)

        if self._grant_in is not None:
            # Use the arbiter's own grant so the monitor is always in phase with real ownership.
            grant = self._grant_in
        else:
            grant = Signal(range(self._ports))
            # Replicate wishbone.Arbiter: ownership is reassigned combinationally as soon as the
            # current owner deasserts CYC, so the reconstructed grant moves on the same cycle as
            # the real arbiter's shared-bus CYC.
            current_cyc = Array(
                Const(0) if intr is None else intr.cyc for intr in self._intrs)[grant]
            with m.If(~current_cyc):
                _round_robin_grant(m, grant=grant, requests=requests)

        capture_starts = []
        capture_stalls = []
        capture_arbs   = []
        for index, intr in enumerate(self._intrs):
            if intr is None:
                raise ValueError(f"Monitor port {index} has no initiator bus attached")

            is_owner = self.port_active[index]
            # Ownership follows the grant, qualified by CYC. Grant retains its last value when no
            # port requests the bus, so the CYC qualification prevents an idle port from being
            # reported as owner. While the port requests, this stays asserted on the final cycle
            # (when a zero-wait response may still arrive).
            m.d.comb += is_owner.eq((grant == index) & intr.cyc)

            has_stall = Feature.STALL in self._signature.features
            response  = intr.ack | getattr(intr, "err", 0) | getattr(intr, "rty", 0)
            if has_stall:
                stalled = intr.stall
            else:
                # On a bus without STALL the subordinate is "not ready" until it responds.
                stalled = intr.cyc & ~response

            # A transfer is presented to the subordinate while the owner asserts STB.
            presenting = is_owner & intr.stb
            completing = presenting & response

            active       = self._port_active[index]
            start_time   = self._port_start[index]
            # ``active`` is a register, so during the current cycle it reflects whether a transfer
            # was already in flight during the previous one. The first presenting cycle of any
            # transfer therefore sees ``active == 0`` and never accumulates continued stall time.
            state        = self.port_state[index]
            arb_cycles   = self.port_arbitration_cycles[index]
            stall_cycles = self.port_stall_cycles[index]
            wait_cycles  = self.port_wait_cycles[index]

            # On the very first cycle of a transfer the latched register still holds the previous
            # value; use the current cycle label combinatorially so a zero-wait transfer gets the
            # right start timestamp in the event captured on that same cycle.
            new_transfer = presenting & ~active
            capture_start = Signal(self._time_width, name=f"port_{index}_capture_start")
            m.d.comb += capture_start.eq(Mux(new_transfer, now, start_time))
            capture_starts.append(capture_start)
            # Likewise, an event on a brand-new transfer's first cycle must report zero waits even
            # though the per-transfer counters are only reset at the end of that cycle.
            capture_stall = Signal(self._time_width, name=f"port_{index}_capture_stall")
            capture_arb   = Signal(self._time_width, name=f"port_{index}_capture_arb")
            m.d.comb += [
                capture_stall.eq(Mux(new_transfer, 0, stall_cycles)),
                capture_arb.eq(Mux(new_transfer, 0, arb_cycles)),
            ]
            capture_stalls.append(capture_stall)
            capture_arbs.append(capture_arb)

            with m.If(~intr.cyc):
                # The request is gone (finished, or withdrawn before it was ever granted). Reset
                # the per-transfer view. An event already recorded for a finished transfer stays
                # in the FIFO; a withdrawn request never produced one.
                m.d.sync += [
                    state.eq(MonitorState.IDLE),
                    active.eq(0),
                    arb_cycles.eq(0),
                    stall_cycles.eq(0),
                    wait_cycles.eq(0),
                ]
            with m.Else():
                with m.If(~is_owner):
                    # Requesting the bus but not granted yet: arbitration wait. This is counted
                    # regardless of whether a transfer has already been presented, so a request
                    # that never reached the subordinate is still distinguishable from a fault.
                    m.d.sync += [
                        state.eq(MonitorState.ARBITRATION),
                        arb_cycles.eq(arb_cycles + 1),
                    ]
                    with m.If(active):
                        # A previously presented transfer is waiting to be granted again.
                        m.d.sync += wait_cycles.eq(wait_cycles + 1)
                with m.Else():
                    with m.If(presenting):
                        with m.If(~active):
                            # First clock cycle of a brand-new transfer (including the first of a
                            # back-to-back pair). Latch the start and reset every per-transfer
                            # counter; this cycle never accumulates stall time even if STALL is
                            # already high, so the new transfer cannot inherit the previous one's.
                            m.d.sync += [
                                active.eq(1),
                                start_time.eq(now),
                                arb_cycles.eq(0),
                                stall_cycles.eq(0),
                                wait_cycles.eq(1),
                                state.eq(Mux(completing, MonitorState.DONE,
                                        Mux(stalled, MonitorState.STALLED,
                                            MonitorState.RESPONSE))),
                            ]
                            with m.If(completing):
                                m.d.sync += active.eq(0)
                        with m.Else():
                            # Continuation of a transfer already in flight.
                            m.d.sync += wait_cycles.eq(wait_cycles + 1)
                            with m.If(completing):
                                # Accepted and responded on this same cycle.
                                m.d.sync += [
                                    state.eq(MonitorState.DONE),
                                    active.eq(0),
                                ]
                            with m.Elif(stalled):
                                # The subordinate keeps refusing the transfer: count another cycle.
                                m.d.sync += [
                                    state.eq(MonitorState.STALLED),
                                    stall_cycles.eq(stall_cycles + 1),
                                ]
                            with m.Else():
                                # Presented and accepted without a response yet.
                                m.d.sync += state.eq(MonitorState.RESPONSE)
                    with m.Else():
                        # Owns the bus but no STB: between transfers of the same bus cycle.
                        m.d.sync += state.eq(MonitorState.RESPONSE)

        # Capture and enqueue an event for every completed transfer. Every port independently
        # reports its own completion (it must own the bus, present STB and get a response); at most
        # one port can own the shared bus in any given cycle, so at most one of these fires.
        fifo = SyncFIFO(width=self._event_layout.size, depth=self._depth)
        m.submodules.fifo = self._fifo = fifo
        event = Signal(self._event_layout)

        port_events    = []
        completions    = []
        for index, intr in enumerate(self._intrs):
            response = intr.ack | getattr(intr, "err", 0) | getattr(intr, "rty", 0)
            completing = Signal(name=f"port_{index}_completing")
            m.d.comb += completing.eq(self.port_active[index] & intr.stb & response)
            completions.append(completing)

            port_event = Signal(self._event_layout, name=f"port_{index}_event")
            m.d.comb += [
                port_event.port.eq(index),
                port_event.adr.eq(intr.adr),
                port_event.sel.eq(intr.sel),
                port_event.we.eq(intr.we),
                port_event.dat_w.eq(intr.dat_w),
                port_event.dat_r.eq(intr.dat_r),
                port_event.start_time.eq(capture_starts[index]),
                port_event.end_time.eq(now),
                port_event.arbitration_cycles.eq(capture_arbs[index]),
                port_event.stall_cycles.eq(capture_stalls[index]),
            ]
            if hasattr(intr, "err"):
                with m.If(intr.err):
                    m.d.comb += port_event.response.eq(MonitorResponse.ERR)
                with m.Elif(getattr(intr, "rty", 0)):
                    m.d.comb += port_event.response.eq(MonitorResponse.RTY)
                with m.Else():
                    m.d.comb += port_event.response.eq(MonitorResponse.ACK)
            else:
                m.d.comb += port_event.response.eq(MonitorResponse.ACK)
            port_events.append(port_event)

        write_en = Signal()
        m.d.comb += write_en.eq(Cat(completions).any())
        # Priority selection of the completing port; mutually exclusive in practice.
        for index in reversed(range(self._ports)):
            with m.If(completions[index]):
                m.d.comb += event.eq(port_events[index])

        m.d.comb += [
            fifo.w_data.eq(event),
            fifo.w_en.eq(write_en),
            self.events.payload.eq(fifo.r_data),
            self.events.valid.eq(fifo.r_rdy),
            fifo.r_en.eq(self.events.ready),
        ]

        with m.If(self.clear):
            m.d.sync += self.overrun.eq(0)
        with m.Elif(write_en & ~fifo.w_rdy):
            # The observer is not draining events fast enough; drop the event but never stall
            # the monitored buses.
            m.d.sync += self.overrun.eq(1)

        return m
