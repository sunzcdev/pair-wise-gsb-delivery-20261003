from amaranth import *
from amaranth.lib import enum, data, wiring
from amaranth.lib.wiring import In, Out, connect, flipped
from amaranth.lib.cdc import FFSynchronizer
from amaranth.lib.fifo import SyncFIFO
from amaranth.utils import bits_for


__all__ = [
    "Parity", "AsyncSerialRX", "AsyncSerialRXFIFO", "AsyncSerialTX", "AsyncSerial",
]


class Parity(enum.Enum):
    """Asynchronous serial parity mode."""
    NONE  = "none"
    MARK  = "mark"
    SPACE = "space"
    EVEN  = "even"
    ODD   = "odd"

    def _compute_bit(self, data):
        cast_data = Value.cast(data)
        if self == self.NONE:
            return Const(0, 0)
        if self == self.MARK:
            return Const(1, 1)
        if self == self.SPACE:
            return Const(0, 1)
        if self == self.EVEN:
            return cast_data.xor()
        if self == self.ODD:
            return ~cast_data.xor()
        assert False # :nocov:


class _FrameLayout(data.StructLayout):
    def __init__(self, data_bits, parity):
        super().__init__({
            "start":  unsigned(1),
            "data":   unsigned(data_bits),
            "parity": unsigned(0 if parity == Parity.NONE else 1),
            "stop":   unsigned(1),
        })


class AsyncSerialRX(wiring.Component):
    class Signature(wiring.Signature):
        """Asynchronous serial receiver signature.

        Parameters
        ----------
        divisor : int
            Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
        divisor_bits : int
            Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
        data_bits : int
            Data bits per frame.
        parity : :class:`Parity`
            Parity mode.

        Interface attributes
        --------------------
        divisor : Signal, in
            Clock divisor.
        data : Signal, out
            Read data. Valid only when ``rdy`` is asserted.
        err.overflow : Signal, out
            Error flag. A new frame has been received, but the previous one was not acknowledged.
        err.frame : Signal, out
            Error flag. The received bits do not fit in a frame.
        err.parity : Signal, out
            Error flag. The parity check has failed.
        rdy : Signal, out
            Read strobe.
        ack : Signal, in
            Read acknowledge. Must be held asserted while data can be read out of the receiver.
        i : Signal, in
            Serial input.

        Raises
        ------
        See :meth:`AsyncSerialRX.Signature.check_parameters`.
        """
        def __init__(self, *, divisor, divisor_bits=None, data_bits=8, parity="none"):
            self.check_parameters(divisor=divisor, divisor_bits=divisor_bits, data_bits=data_bits,
                                  parity=parity)
            self._divisor      = divisor
            self._divisor_bits = divisor_bits if divisor_bits is not None else bits_for(divisor)
            self._data_bits    = data_bits
            self._parity       = Parity(parity)

            super().__init__({
                "divisor": In(unsigned(self._divisor_bits), init=self._divisor),
                "data":    Out(unsigned(self._data_bits)),
                "err":     Out(data.StructLayout({"overflow": 1, "frame": 1, "parity": 1})),
                "rdy":     Out(unsigned(1)),
                "ack":     In(unsigned(1)),
                "i":       In(unsigned(1), init=1),
            })

        @classmethod
        def check_parameters(cls, *, divisor, divisor_bits=None, data_bits=8, parity="none"):
            """Validate signature parameters.

            Raises
            ------
            :exc:`TypeError`
                If ``divisor`` is not an integer greater than or equal to 5.
            :exc:`TypeError`
                If ``divisor_bits`` is not `None` and not an integer greater than or equal to
                ``bits_for(divisor)``.
            :exc:`TypeError`
                If ``data_bits`` is not an integer greater than or equal to 0.
            :exc:`ValueError`
                If ``parity`` is not a :class:`Parity` member.
            """
            # The clock divisor must be >= 5 to keep the receiver FSM synchronized with its input
            # during a DONE->IDLE->BUSY transition.
            AsyncSerial.Signature._check_divisor(divisor, divisor_bits, min_divisor=5)
            if not isinstance(data_bits, int) or data_bits < 0:
                raise TypeError(f"Data bits must be a non-negative integer, not {data_bits!r}")
            # Raise a ValueError if parity is invalid.
            Parity(parity)

        @property
        def divisor(self):
            return self._divisor

        @property
        def divisor_bits(self):
            return self._divisor_bits

        @property
        def data_bits(self):
            return self._data_bits

        @property
        def parity(self):
            return self._parity

        def __eq__(self, other):
            """Compare signatures.

            Two signatures are equal if they have the same divisor value, divisor bits,
            data bits, and parity.
            """
            return (isinstance(other, AsyncSerialRX.Signature) and
                    self.divisor == other.divisor and
                    self.divisor_bits == other.divisor_bits and
                    self.data_bits == other.data_bits and
                    self.parity == other.parity)

        def __repr__(self):
            return f"AsyncSerialRX.Signature({self.members!r})"

    """Asynchronous serial receiver.

    Parameters
    ----------
    divisor : int
        Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
    divisor_bits : int
        Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
    data_bits : int
        Data bits per frame.
    parity : :class:`Parity`
        Parity mode.
    pins : :class:`amaranth.lib.io.Pin`
        UART pins. Optional. See :class:`amaranth_boards.resources.UARTResource` for layout.
        If provided, the ``i`` port of the receiver is internally connected to ``pins.rx.i``.

    Raises
    ------
    See :meth:`AsyncSerialRX.Signature.check_parameters`.
    """
    def __init__(self, *, divisor, divisor_bits=None, data_bits=8, parity="none", pins=None):
        super().__init__(self.Signature(divisor=divisor, divisor_bits=divisor_bits,
                                        data_bits=data_bits, parity=parity))
        self._pins = pins

    def elaborate(self, platform):
        m = Module()

        timer = Signal.like(self.divisor)
        shreg = Signal(_FrameLayout(len(self.data), self.signature.parity))
        bitno = Signal(range(len(shreg.as_value())))

        if self._pins is not None:
            m.submodules += FFSynchronizer(self._pins.rx.i, self.i, init=1)

        with m.FSM() as fsm:
            with m.State("IDLE"):
                with m.If(~self.i):
                    m.d.sync += [
                        bitno.eq(len(shreg.as_value()) - 1),
                        timer.eq(self.divisor >> 1),
                    ]
                    m.next = "BUSY"

            with m.State("BUSY"):
                with m.If(timer != 0):
                    m.d.sync += timer.eq(timer - 1)
                with m.Else():
                    m.d.sync += [
                        shreg.eq(Cat(shreg.as_value()[1:], self.i)),
                        bitno.eq(bitno - 1),
                        timer.eq(self.divisor - 1),
                    ]
                    with m.If(bitno == 0):
                        m.next = "DONE"

            with m.State("DONE"):
                with m.If(self.ack):
                    m.d.sync += [
                        self.data.eq(shreg.data),
                        self.err.frame .eq(~((shreg.start == 0) & (shreg.stop == 1))),
                        self.err.parity.eq(~(shreg.parity ==
                                             self.signature.parity._compute_bit(shreg.data))),
                    ]
                m.d.sync += self.err.overflow.eq(~self.ack)
                m.next = "IDLE"

        with m.If(self.ack):
            m.d.sync += self.rdy.eq(fsm.ongoing("DONE"))

        return m


class _RXFIFOEntryLayout(data.StructLayout):
    """Layout of one completed frame kept in the :class:`AsyncSerialRXFIFO` buffer.

    Every entry carries the payload together with the data width that was in effect at the
    frame's start bit, so a value that was acknowledged can never be separated from the word
    width it was received with.
    """
    def __init__(self, max_data_bits, width_bits, parity):
        super().__init__({
            "data":      unsigned(max_data_bits),
            "data_bits": unsigned(width_bits),
            "frame":     unsigned(1),
            "parity":    unsigned(0 if parity == Parity.NONE else 1),
        })


class AsyncSerialRXFIFO(wiring.Component):
    """Asynchronous serial receiver with a FIFO and per-frame selectable data width.

    Unlike :class:`AsyncSerialRX`, whose data width is fixed at elaboration, the data width of
    this receiver can be changed at run time. The value on the ``data_bits`` input is sampled at
    every start bit and latched for the whole frame: a frame keeps the width it began with even
    if the input is changed while it is being received. The new width only takes effect at the
    start of the next frame. This makes the boundary between an old-format frame and a
    new-format frame unambiguous, and a frame can never borrow bits from (or lose bits to) the
    frame that follows it.

    Every completed frame is pushed into an internal FIFO as a record of the payload, the data
    width the frame was actually received with, and its frame/parity error flags. Frames are
    never assembled from the bits of another frame: while the FIFO is full a newly completed
    frame is dropped and the sticky ``overflow`` flag is raised, and bits of the undeliverable
    frame are never merged into a later frame.

    Parameters
    ----------
    divisor : int
        Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
    divisor_bits : int
        Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
    data_widths : iterable of int
        Supported data widths, in bits, in strictly ascending order. Defaults to ``(8,)``.
        Width 9 (or any other width in the list) can be selected per frame through
        the ``data_bits`` input.
    parity : :class:`Parity`
        Parity mode.
    depth : int
        Number of completed frames the FIFO can hold.
    pins : :class:`amaranth.lib.io.Pin`
        UART pins. Optional. If provided, the ``i`` port is internally connected to ``pins.rx.i``.

    Raises
    ------
    See :meth:`AsyncSerialRXFIFO.Signature.check_parameters`.
    """
    class Signature(wiring.Signature):
        """Asynchronous serial FIFO receiver signature.

        Parameters
        ----------
        divisor : int
            Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
        divisor_bits : int
            Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
        data_widths : iterable of int
            Supported data widths, in bits, in strictly ascending order.
        parity : :class:`Parity`
            Parity mode.
        depth : int
            FIFO depth in completed frames.

        Interface attributes
        --------------------
        divisor : Signal, in
            Clock divisor.
        data_bits : Signal, in
            Data width, in bits, to use for the frame starting at the next start bit. Sampled at
            the start bit of every frame and held for that frame. If it requests a width that is
            not among ``data_widths``, the narrowest supported width is used and the frame is
            flagged with a frame error.
        r_data : Signal, out
            Read data of the oldest completed frame. Valid only while ``r_rdy`` is asserted.
        r_data_bits : Signal, out
            Data width, in bits, the oldest frame was actually received with.
        r_err.frame : Signal, out
            Frame error flag of the oldest frame (invalid start/stop bit or an unsupported
            width requested at its start bit).
        r_err.parity : Signal, out
            Parity error flag of the oldest frame.
        r_rdy : Signal, out
            Read ready. Asserted while the FIFO holds at least one completed frame.
        r_en : Signal, in
            Read enable. Pops the oldest frame when asserted together with ``r_rdy``.
        overflow : Signal, out
            Sticky flag. A completed frame was dropped because the FIFO was full. Cleared by
            asserting ``overflow_ack``.
        overflow_ack : Signal, in
            Acknowledge that clears the sticky ``overflow`` flag.
        i : Signal, in
            Serial input.

        Raises
        ------
        See :meth:`AsyncSerialRXFIFO.Signature.check_parameters`.
        """
        def __init__(self, *, divisor, divisor_bits=None, data_widths=(8,), parity="none",
                     depth=4):
            self.check_parameters(divisor=divisor, divisor_bits=divisor_bits,
                                  data_widths=data_widths, parity=parity, depth=depth)
            self._divisor      = divisor
            self._divisor_bits = divisor_bits if divisor_bits is not None else bits_for(divisor)
            self._data_widths  = tuple(data_widths)
            self._parity       = Parity(parity)
            self._depth        = depth
            width_bits         = bits_for(self._data_widths[-1])

            super().__init__({
                "divisor":       In(unsigned(self._divisor_bits), init=self._divisor),
                "data_bits":     In(unsigned(width_bits), init=self._data_widths[0]),
                "r_data":        Out(unsigned(self._data_widths[-1])),
                "r_data_bits":   Out(unsigned(width_bits)),
                "r_err":         Out(data.StructLayout({"frame": 1, "parity": 1})),
                "r_rdy":         Out(unsigned(1)),
                "r_en":          In(unsigned(1)),
                "overflow":      Out(unsigned(1)),
                "overflow_ack":  In(unsigned(1)),
                "i":             In(unsigned(1), init=1),
            })

        @classmethod
        def check_parameters(cls, *, divisor, divisor_bits=None, data_widths=(8,),
                             parity="none", depth=4):
            """Validate signature parameters.

            Raises
            ------
            :exc:`TypeError`
                If ``divisor`` is not an integer greater than or equal to 5.
            :exc:`TypeError`
                If ``divisor_bits`` is not `None` and not an integer greater than or equal to
                ``bits_for(divisor)``.
            :exc:`TypeError`
                If ``data_widths`` is not a non-empty iterable of distinct non-negative integers
                in strictly ascending order.
            :exc:`TypeError`
                If ``depth`` is not an integer greater than or equal to 1.
            :exc:`ValueError`
                If ``parity`` is not a :class:`Parity` member.
            """
            # The clock divisor must be >= 5 to keep the receiver FSM synchronized with its input
            # during a DONE->IDLE->BUSY transition.
            AsyncSerial.Signature._check_divisor(divisor, divisor_bits, min_divisor=5)
            widths = tuple(data_widths)
            if (not widths or
                    any(not isinstance(width, int) or width < 0 for width in widths) or
                    any(a >= b for a, b in zip(widths, widths[1:]))):
                raise TypeError(f"Data widths must be a non-empty iterable of distinct "
                                f"non-negative integers in strictly ascending order, "
                                f"not {data_widths!r}")
            if not isinstance(depth, int) or depth < 1:
                raise TypeError(f"FIFO depth must be a positive integer, not {depth!r}")
            # Raise a ValueError if parity is invalid.
            Parity(parity)

        @property
        def divisor(self):
            return self._divisor

        @property
        def divisor_bits(self):
            return self._divisor_bits

        @property
        def data_widths(self):
            return self._data_widths

        @property
        def parity(self):
            return self._parity

        @property
        def depth(self):
            return self._depth

        def __eq__(self, other):
            """Compare signatures.

            Two signatures are equal if they have the same divisor value, divisor bits,
            data widths, parity, and FIFO depth.
            """
            return (isinstance(other, AsyncSerialRXFIFO.Signature) and
                    self.divisor == other.divisor and
                    self.divisor_bits == other.divisor_bits and
                    self.data_widths == other.data_widths and
                    self.parity == other.parity and
                    self.depth == other.depth)

        def __repr__(self):
            return f"AsyncSerialRXFIFO.Signature({self.members!r})"

    def __init__(self, *, divisor, divisor_bits=None, data_widths=(8,), parity="none", depth=4,
                 pins=None):
        super().__init__(self.Signature(divisor=divisor, divisor_bits=divisor_bits,
                                        data_widths=data_widths, parity=parity, depth=depth))
        self._pins = pins

    def elaborate(self, platform):
        m = Module()

        max_bits  = self.signature.data_widths[-1]
        width_bits = bits_for(max_bits)
        parity_en = self.signature.parity != Parity.NONE

        timer = Signal.like(self.divisor)
        # Number of bits in the widest supported frame: start + data + parity + stop.
        frame_max = 1 + max_bits + (1 if parity_en else 0) + 1
        # Plain shift vector sized for the widest frame. Each received bit is shifted in from the
        # MSB, so after a frame completes its bits occupy the high positions; the DONE state shifts
        # them right by the number of unused positions to recover start/payload/stop by the
        # latched width. Narrower frames simply leave more high positions unused.
        shreg = Signal(frame_max)
        bitno = Signal(range(frame_max + 1))
        # Data width latched at the start bit of the frame currently being received.
        frame_n = Signal(unsigned(width_bits), init=self.signature.data_widths[0])
        # Set at the start bit when the requested width is unsupported.
        width_err = Signal()

        # Decode the run-time width request into a supported width, flagging unsupported values.
        current_n = Signal(unsigned(width_bits))
        current_err = Signal()
        width_match = Cat(self.data_bits == width
                          for width in self.signature.data_widths).any()
        # Default to the narrowest supported width (clamp); each later assignment overrides the
        # earlier one, so ascending order selects the greatest supported width not exceeding the
        # requested one.
        m.d.comb += [
            current_n.eq(self.signature.data_widths[0]),
            current_err.eq(~width_match),
        ]
        for width in self.signature.data_widths:
            with m.If(self.data_bits >= width):
                m.d.comb += current_n.eq(width)

        entry_layout = _RXFIFOEntryLayout(max_bits, width_bits, self.signature.parity)
        fifo = SyncFIFO(width=len(Signal(entry_layout).as_value()),
                        depth=self.signature.depth)
        m.submodules.fifo = fifo

        # The head entry of the FIFO is always exposed while r_rdy is asserted.
        head = Signal(entry_layout)
        m.d.comb += [
            head.as_value().eq(fifo.r_data),
            self.r_data.eq(head.data),
            self.r_data_bits.eq(head.data_bits),
            self.r_err.frame.eq(head.frame),
            fifo.r_en.eq(self.r_en),
            self.r_rdy.eq(fifo.r_rdy),
        ]
        if parity_en:
            m.d.comb += self.r_err.parity.eq(head.parity)
        else:
            m.d.comb += self.r_err.parity.eq(0)

        if self._pins is not None:
            m.submodules += FFSynchronizer(self._pins.rx.i, self.i, init=1)

        with m.FSM() as fsm:
            with m.State("IDLE"):
                with m.If(~self.i):
                    # The width is owned at the actual frame start; a change during reception
                    # cannot alter this frame, and the new width only applies to the next frame.
                    # Size this frame from the width requested *now* (``current_n``); the value is
                    # also latched into ``frame_n`` for use once the frame has been shifted in.
                    m.d.sync += [
                        frame_n.eq(current_n),
                        width_err.eq(current_err),
                        bitno.eq((1 + current_n + (1 if parity_en else 0) + 1) - 1),
                        timer.eq(self.divisor >> 1),
                    ]
                    m.next = "BUSY"

            with m.State("BUSY"):
                with m.If(timer != 0):
                    m.d.sync += timer.eq(timer - 1)
                with m.Else():
                    m.d.sync += [
                        shreg.eq(Cat(shreg[1:], self.i)),
                        bitno.eq(bitno - 1),
                        timer.eq(self.divisor - 1),
                    ]
                    with m.If(bitno == 0):
                        m.next = "DONE"

            with m.State("DONE"):
                # The shift vector is sized for the widest frame but a frame only shifts in its
                # own bits, so right-align it by the number of unused high positions. After that
                # the frame reads: start at bit 0, payload at bits 1..frame_n, an optional parity
                # bit above it, and the stop bit at the highest position. This makes every field
                # attributable to its own frame regardless of the frame's actual width.
                frame_bits = 1 + frame_n + (1 if parity_en else 0) + 1
                offset = Signal(range(frame_max + 1))
                m.d.comb += offset.eq(frame_max - frame_bits)
                aligned = shreg >> offset

                start_bit = aligned[0]
                payload = Signal(max_bits)
                m.d.comb += payload.eq((aligned >> 1) & ((1 << frame_n) - 1))
                if parity_en:
                    parity_in = aligned.bit_select(1 + frame_n, 1)
                    stop_index = 1 + frame_n + 1
                else:
                    stop_index = 1 + frame_n
                stop_bit = aligned.bit_select(stop_index, 1)
                frame_bad = Signal()
                m.d.comb += frame_bad.eq(width_err |
                                         ~((start_bit == 0) & (stop_bit == 1)))

                entry = Signal(entry_layout)
                m.d.comb += [
                    entry.data.eq(payload),
                    entry.data_bits.eq(frame_n),
                    entry.frame.eq(frame_bad),
                ]
                if parity_en:
                    # `payload` is zero-extended above frame_n, so its parity is that of the
                    # bits actually belonging to this frame.
                    m.d.comb += entry.parity.eq(
                        ~(parity_in ==
                          self.signature.parity._compute_bit(payload)))
                m.d.comb += fifo.w_data.eq(entry.as_value())

                with m.If(fifo.w_rdy):
                    m.d.comb += fifo.w_en.eq(1)
                with m.Else():
                    # The FIFO is full: drop this frame and raise the sticky overflow flag.
                    # Bits of this frame are never used to complete another frame.
                    m.d.sync += self.overflow.eq(1)
                m.next = "IDLE"

        with m.If(self.overflow_ack):
            m.d.sync += self.overflow.eq(0)

        return m


class AsyncSerialTX(wiring.Component):
    class Signature(wiring.Signature):
        """Asynchronous serial transmitter signature.

        Parameters
        ----------
        divisor : int
            Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
        divisor_bits : int
            Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
        data_bits : int
            Data bits per frame.
        parity : :class:`Parity`
            Parity mode.

        Interface attributes
        --------------------
        divisor : Signal, in
            Clock divisor.
        data : Signal, in
            Write data. Valid only when ``ack`` is asserted.
        rdy : Signal, out
            Write ready. Asserted when the transmitter is ready to transmit data.
        ack : Signal, in
            Write strobe. Data gets transmitted when both ``rdy`` and ``ack`` are asserted.
        o : Signal, out
            Serial output.

        Raises
        ------
        See :meth:`AsyncSerialTX.Signature.check_parameters`.
        """
        def __init__(self, *, divisor, divisor_bits=None, data_bits=8, parity="none"):
            self.check_parameters(divisor=divisor, divisor_bits=divisor_bits, data_bits=data_bits,
                                  parity=parity)
            self._divisor      = divisor
            self._divisor_bits = divisor_bits if divisor_bits is not None else bits_for(divisor)
            self._data_bits    = data_bits
            self._parity       = Parity(parity)

            super().__init__({
                "divisor": In(unsigned(self._divisor_bits), init=self._divisor),
                "data":    In(unsigned(self._data_bits)),
                "rdy":     Out(unsigned(1)),
                "ack":     In(unsigned(1)),
                "o":       Out(unsigned(1), init=1),
            })

        @classmethod
        def check_parameters(cls, *, divisor, divisor_bits=None, data_bits=8, parity="none"):
            """Validate signature parameters.

            Raises
            ------
            :exc:`TypeError`
                If ``divisor`` is not an integer greater than or equal to 1.
            :exc:`TypeError`
                If ``divisor_bits`` is not `None` and not an integer greater than or equal to
                ``bits_for(divisor)``.
            :exc:`TypeError`
                If ``data_bits`` is not an integer greater than or equal to 0.
            :exc:`ValueError`
                If ``parity`` is not a :class:`Parity` member.
            """
            AsyncSerial.Signature._check_divisor(divisor, divisor_bits, min_divisor=1)
            if not isinstance(data_bits, int) or data_bits < 0:
                raise TypeError(f"Data bits must be a non-negative integer, not {data_bits!r}")
            # Raise a ValueError if parity is invalid.
            Parity(parity)

        @property
        def divisor(self):
            return self._divisor

        @property
        def divisor_bits(self):
            return self._divisor_bits

        @property
        def data_bits(self):
            return self._data_bits

        @property
        def parity(self):
            return self._parity

        def __eq__(self, other):
            """Compare signatures.

            Two signatures are equal if they have the same divisor value, divisor bits,
            data bits, and parity.
            """
            return (isinstance(other, AsyncSerialTX.Signature) and
                    self.divisor == other.divisor and
                    self.divisor_bits == other.divisor_bits and
                    self.data_bits == other.data_bits and
                    self.parity == other.parity)

        def __repr__(self):
            return f"AsyncSerialTX.Signature({self.members!r})"

    """Asynchronous serial transmitter.

    Parameters
    ----------
    divisor : int
        Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
    divisor_bits : int
        Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
    data_bits : int
        Data bits per frame.
    parity : :class:`Parity`
        Parity mode.
    pins : :class:`amaranth.lib.io.Pin`
        UART pins. Optional. See :class:`amaranth_boards.resources.UARTResource` for layout.
        If provided, the ``o`` port of the transmitter is internally connected to ``pins.tx.o``.

    Raises
    ------
    See :class:`AsyncSerialTX.Signature.check_parameters`.
    """
    def __init__(self, *, divisor, divisor_bits=None, data_bits=8, parity="none", pins=None):
        super().__init__(signature=self.Signature(divisor=divisor, divisor_bits=divisor_bits,
                                                  data_bits=data_bits, parity=parity))
        self._pins = pins

    def elaborate(self, platform):
        m = Module()

        timer = Signal.like(self.divisor)
        shreg = Signal(_FrameLayout(len(self.data), self.signature.parity))
        bitno = Signal(range(len(shreg.as_value())))

        if self._pins is not None:
            m.d.comb += self._pins.tx.o.eq(self.o)

        with m.FSM():
            with m.State("IDLE"):
                m.d.comb += self.rdy.eq(1)
                with m.If(self.ack):
                    m.d.sync += [
                        shreg.start .eq(0),
                        shreg.data  .eq(self.data),
                        shreg.parity.eq(self.signature.parity._compute_bit(self.data)),
                        shreg.stop  .eq(1),
                        bitno.eq(len(shreg.as_value()) - 1),
                        timer.eq(self.divisor - 1),
                    ]
                    m.next = "BUSY"

            with m.State("BUSY"):
                with m.If(timer != 0):
                    m.d.sync += timer.eq(timer - 1)
                with m.Else():
                    m.d.sync += [
                        Cat(self.o, shreg).eq(shreg),
                        bitno.eq(bitno - 1),
                        timer.eq(self.divisor - 1),
                    ]
                    with m.If(bitno == 0):
                        m.next = "IDLE"

        return m


class AsyncSerial(wiring.Component):
    class Signature(wiring.Signature):
        """Asynchronous serial transceiver signature.

        Parameters
        ----------
        divisor : int
            Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
        divisor_bits : int
            Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
        data_bits : int
            Data bits per frame.
        parity : :class:`Parity`
            Parity mode.

        Interface attributes
        --------------------
        divisor : Signal, in
            Clock divisor. It is internally connected to ``rx.divisor`` and ``tx.divisor``.
        rx : :class:`wiring.Interface`
            Receiver interface. See :class:`AsyncSerialRX.Signature`.
        tx : :class:`wiring.Interface`
            Transmitter interface. See :class:`AsyncSerialTX.Signature`.

        Raises
        ------
        See :meth:`AsyncSerial.Signature.check_parameters`.
        """
        def __init__(self, *, divisor, divisor_bits=None, data_bits=8, parity="none"):
            rx_sig = AsyncSerialRX.Signature(divisor=divisor, divisor_bits=divisor_bits,
                                             data_bits=data_bits, parity=parity)
            tx_sig = AsyncSerialTX.Signature(divisor=divisor, divisor_bits=divisor_bits,
                                             data_bits=data_bits, parity=parity)

            assert rx_sig.members["divisor"] == tx_sig.members["divisor"]
            divisor_shape = rx_sig.members["divisor"].shape
            divisor_init  = rx_sig.members["divisor"].init

            super().__init__({
                "divisor": In(divisor_shape, init=divisor_init),
                "rx":      Out(rx_sig),
                "tx":      Out(tx_sig),
            })

        @classmethod
        def _check_divisor(cls, divisor, divisor_bits, min_divisor=1):
            if not isinstance(divisor, int) or divisor < min_divisor:
                raise TypeError(f"Divisor initial value must be an integer greater than or equal "
                                f"to {min_divisor}, not {divisor!r}")
            if divisor_bits is not None:
                min_divisor_bits = bits_for(divisor)
                if not isinstance(divisor_bits, int) or divisor_bits < min_divisor_bits:
                    raise TypeError(f"Divisor bits must be an integer greater than or equal to "
                                    f"{min_divisor_bits}, not {divisor_bits!r}")

        @classmethod
        def check_parameters(cls, *, divisor, divisor_bits=None, data_bits=8, parity="none"):
            """Validate signature parameters.

            Raises
            ------
            :exc:`TypeError`
                If ``divisor`` is not an integer greater than or equal to 5.
            :exc:`TypeError`
                If ``divisor_bits`` is not `None` and not an integer greater than or equal to
                ``bits_for(divisor)``.
            :exc:`TypeError`
                If ``data_bits`` is not an integer greater than or equal to 0.
            :exc:`ValueError`
                If ``parity`` is not a :class:`Parity` member.
            """
            AsyncSerialRX.Signature.check_parameters(divisor=divisor, divisor_bits=divisor_bits,
                                                     data_bits=data_bits, parity=parity)
            AsyncSerialTX.Signature.check_parameters(divisor=divisor, divisor_bits=divisor_bits,
                                                     data_bits=data_bits, parity=parity)

        @property
        def divisor(self):
            return self.members["rx"].signature.divisor

        @property
        def divisor_bits(self):
            return self.members["rx"].signature.divisor_bits

        @property
        def data_bits(self):
            return self.members["rx"].signature.data_bits

        @property
        def parity(self):
            return self.members["rx"].signature.parity

        def __eq__(self, other):
            """Compare signatures.

            Two signatures are equal if they have the same divisor value, divisor bits,
            data bits, and parity.
            """
            return (isinstance(other, AsyncSerial.Signature) and
                    self.divisor == other.divisor and
                    self.divisor_bits == other.divisor_bits and
                    self.data_bits == other.data_bits and
                    self.parity == other.parity)

        def __repr__(self):
            return f"AsyncSerial.Signature({self.members!r})"

    """Asynchronous serial transceiver.

    Parameters
    ----------
    divisor : int
        Clock divisor initial value. Should be set to ``int(clk_frequency // baudrate)``.
    divisor_bits : int
        Clock divisor width. Optional. If omitted, ``bits_for(divisor)`` is used instead.
    data_bits : int
        Data bits per frame.
    parity : :class:`Parity`
        Parity mode.
    pins : :class:`amaranth.lib.io.Pin`
        UART pins. Optional. See :class:`amaranth_boards.resources.UARTResource` for layout.
        If provided, the ``rx.i`` and ``tx.o`` ports of the transceiver are internally connected
        to ``pins.rx.i`` and ``pins.tx.o``, respectively.

    Raises
    ------
    See :meth:`AsyncSerial.Signature.check_parameters`.
    """
    def __init__(self, *, divisor, divisor_bits=None, data_bits=8, parity="none", pins=None):
        super().__init__(self.Signature(divisor=divisor, divisor_bits=divisor_bits,
                                        data_bits=data_bits, parity=parity))
        self._pins = pins

    def elaborate(self, platform):
        m = Module()

        rx = AsyncSerialRX(divisor=self.signature.divisor,
                           divisor_bits=self.signature.divisor_bits,
                           data_bits=self.signature.data_bits,
                           parity=self.signature.parity)
        tx = AsyncSerialTX(divisor=self.signature.divisor,
                           divisor_bits=self.signature.divisor_bits,
                           data_bits=self.signature.data_bits,
                           parity=self.signature.parity)
        m.submodules.rx = rx
        m.submodules.tx = tx

        m.d.comb += [
            self.rx.divisor.eq(self.divisor),
            self.tx.divisor.eq(self.divisor),
        ]

        if self._pins is not None:
            m.submodules += FFSynchronizer(self._pins.rx.i, self.rx.i, init=1)
            m.d.comb += self._pins.tx.o.eq(self.tx.o)

        connect(m, flipped(self.rx), rx)
        connect(m, flipped(self.tx), tx)

        return m
