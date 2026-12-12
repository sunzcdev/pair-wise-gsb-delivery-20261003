from amaranth import *
from amaranth.lib import enum, wiring
from amaranth.lib.wiring import In, Out, flipped, connect

from . import csr


__all__ = ["PinMode", "DriveStatus", "PinSignature", "Peripheral"]


class PinMode(enum.Enum, shape=unsigned(2)):
    """GPIO pin mode.

    The 2-bit values of this enumeration can be written to a :class:`Peripheral.Mode` field to
    configure the pins of a :class:`Peripheral`.
    """

    #: `Input-only` mode.
    #:
    #: The pin output is disabled but remains connected to its :class:`Peripheral.Output` field.
    #: Its :attr:`Peripheral.alt_mode` bit is wired to 0.
    INPUT_ONLY = 0b00

    #: `Push-pull` mode.
    #:
    #: The pin output is enabled and connected to its :class:`Peripheral.Output` field. Its
    #: :attr:`Peripheral.alt_mode` bit is wired to 0.
    PUSH_PULL = 0b01

    #: `Open-drain` mode.
    #:
    #: The pin output is enabled when the value of its :class:`Peripheral.Output` field is 0, and
    #: is itself wired to 0. Its :attr:`Peripheral.alt_mode` bit is wired to 0.
    OPEN_DRAIN = 0b10

    #: `Alternate` mode.
    #:
    #: The pin output is disabled but remains connected to its :class:`Peripheral.Output` field.
    #: Its :attr:`Peripheral.alt_mode` bit is wired to 1.
    ALTERNATE = 0b11


class DriveStatus(enum.Enum, shape=unsigned(2)):
    """Drive observation status of one GPIO pin.

    The status is only meaningful for the current drive generation of a pin. A pin is judged
    only while its output enable is asserted from the actual pin waveform:

    * push-pull mode drives the current :class:`Peripheral.Output` value;
    * open-drain mode drives ``0`` while :class:`Peripheral.Output` is ``0``;
    * input-only, alternate, and released open-drain configurations do not drive the line.

    A newly started drive generation remains :attr:`PENDING` until the configured observation
    window has elapsed. The synchronized input value is then compared with the value currently
    driven by the pin. A stale sample from an earlier generation can therefore never confirm a
    later write.
    """

    #: The pin is not actively driving the line. No drive judgement is performed.
    RELEASED = 0b00

    #: The pin is driving the line, but the observation window for its current driven value
    #: has not elapsed yet.
    PENDING = 0b01

    #: The observation window elapsed and the synchronized pin value matches the driven value.
    CONFIRMED = 0b10

    #: The observation window elapsed and the synchronized pin value does not match the driven
    #: value. This indicates a sustained external drive conflict or an inability to reach the
    #: requested level.
    CONFLICT = 0b11


class PinSignature(wiring.Signature):
    """GPIO pin signature.

    Interface attributes
    --------------------
    i : :class:`Signal`
        Input.
    o : :class:`Signal`
        Output.
    oe : :class:`Signal`
        Output enable.
    """
    def __init__(self):
        super().__init__({
            "i":  In(unsigned(1)),
            "o":  Out(unsigned(1)),
            "oe": Out(unsigned(1)),
        })


class Peripheral(wiring.Component):
    class Mode(csr.Register, access="rw"):
        """Mode register.

        This :class:`csr.Register` contains an array of ``pin_count`` read/write fields. Each field
        is 2-bit wide and its possible values are defined by the :class:`PinMode` enumeration.

        If ``pin_count`` is 8, then the register has the following fields:

        .. bitfield::
            :bits: 16

                [
                    { "name": "pin[0]", "bits": 2, "attr": "RW" },
                    { "name": "pin[1]", "bits": 2, "attr": "RW" },
                    { "name": "pin[2]", "bits": 2, "attr": "RW" },
                    { "name": "pin[3]", "bits": 2, "attr": "RW" },
                    { "name": "pin[4]", "bits": 2, "attr": "RW" },
                    { "name": "pin[5]", "bits": 2, "attr": "RW" },
                    { "name": "pin[6]", "bits": 2, "attr": "RW" },
                    { "name": "pin[7]", "bits": 2, "attr": "RW" },
                ]

        Parameters
        ----------
        pin_count : :class:`int`
            Number of GPIO pins.
        """
        def __init__(self, pin_count):
            super().__init__({
                "pin": [csr.Field(csr.action.RW, PinMode) for _ in range(pin_count)],
            })

    class Input(csr.Register, access="r"):
        """Input register.

        This :class:`csr.Register` contains an array of ``pin_count`` read-only fields. Each field
        is 1-bit wide and driven by the input of its associated pin in the :attr:`Peripheral.pins`
        array.

        Values sampled from pin inputs go through :attr:`Peripheral.input_stages` synchronization
        stages (on a rising edge of ``ClockSignal("sync")``) before reaching the register.

        If ``pin_count`` is 8, then the register has the following fields:

        .. bitfield::
            :bits: 8

                [
                    { "name": "pin[0]", "bits": 1, "attr": "R" },
                    { "name": "pin[1]", "bits": 1, "attr": "R" },
                    { "name": "pin[2]", "bits": 1, "attr": "R" },
                    { "name": "pin[3]", "bits": 1, "attr": "R" },
                    { "name": "pin[4]", "bits": 1, "attr": "R" },
                    { "name": "pin[5]", "bits": 1, "attr": "R" },
                    { "name": "pin[6]", "bits": 1, "attr": "R" },
                    { "name": "pin[7]", "bits": 1, "attr": "R" },
                ]

        Parameters
        ----------
        pin_count : :class:`int`
            Number of GPIO pins.
        """
        def __init__(self, pin_count):
            super().__init__({
                "pin": [csr.Field(csr.action.R, unsigned(1)) for _ in range(pin_count)],
            })

    class Output(csr.Register, access="rw"):
        """Output register.

        This :class:`csr.Register` contains an array of ``pin_count`` read/write fields. Each field
        is 1-bit wide and drives the output of its associated pin in the :attr:`Peripheral.pins`
        array, depending on its associated :class:`~Peripheral.Mode` field.

        If ``pin_count`` is 8, then the register has the following fields:

        .. bitfield::
            :bits: 8

                [
                    { "name": "pin[0]", "bits": 1, "attr": "RW" },
                    { "name": "pin[1]", "bits": 1, "attr": "RW" },
                    { "name": "pin[2]", "bits": 1, "attr": "RW" },
                    { "name": "pin[3]", "bits": 1, "attr": "RW" },
                    { "name": "pin[4]", "bits": 1, "attr": "RW" },
                    { "name": "pin[5]", "bits": 1, "attr": "RW" },
                    { "name": "pin[6]", "bits": 1, "attr": "RW" },
                    { "name": "pin[7]", "bits": 1, "attr": "RW" },
                ]

        Parameters
        ----------
        pin_count : :class:`int`
            Number of GPIO pins.
        """
        class _FieldAction(csr.FieldAction):
            def __init__(self):
                super().__init__(shape=unsigned(1), access="rw", members=(
                    ("data", Out(unsigned(1))),
                    ("set",  In(unsigned(1))),
                    ("clr",  In(unsigned(1))),
                ))
                self._storage = Signal(unsigned(1))

            def elaborate(self, platform):
                m = Module()

                with m.If(self.set != self.clr):
                    m.d.sync += self._storage.eq(self.set)
                with m.Elif(self.port.w_stb):
                    m.d.sync += self._storage.eq(self.port.w_data)

                m.d.comb += [
                    self.port.r_data.eq(self._storage),
                    self.data.eq(self._storage),
                ]

                return m

        def __init__(self, pin_count):
            super().__init__({
                "pin": [csr.Field(self._FieldAction) for _ in range(pin_count)],
            })

    class SetClr(csr.Register, access="w"):
        """Output set/clear register.

        This :class:`csr.Register` contains an array of ``pin_count`` write-only fields. Each field
        is 2-bit wide; writing it can modify its associated :class:`~Peripheral.Output` field as a
        side-effect.

        If ``pin_count`` is 8, then the register has the following fields:

        .. bitfield::
            :bits: 16

                [
                    { "name": "pin[0]", "bits": 2, "attr": "W" },
                    { "name": "pin[1]", "bits": 2, "attr": "W" },
                    { "name": "pin[2]", "bits": 2, "attr": "W" },
                    { "name": "pin[3]", "bits": 2, "attr": "W" },
                    { "name": "pin[4]", "bits": 2, "attr": "W" },
                    { "name": "pin[5]", "bits": 2, "attr": "W" },
                    { "name": "pin[6]", "bits": 2, "attr": "W" },
                    { "name": "pin[7]", "bits": 2, "attr": "W" },
                ]

        - Writing `0b01` to a field sets its associated :class:`~Peripheral.Output` field.
        - Writing `0b10` to a field clears its associated :class:`~Peripheral.Output` field.
        - Writing `0b00` or `0b11` to a field has no side-effect.

        Parameters
        ----------
        pin_count : :class:`int`
            Number of GPIO pins.
        """
        def __init__(self, pin_count):
            pin_fields = {
                "set": csr.Field(csr.action.W, unsigned(1)),
                "clr": csr.Field(csr.action.W, unsigned(1)),
            }
            super().__init__({
                "pin": [pin_fields for _ in range(pin_count)],
            })

    class Status(csr.Register, access="r"):
        """Drive observation status register.

        This :class:`csr.Register` contains an array of ``pin_count`` read-only fields. Each
        field is 2-bit wide and uses :class:`DriveStatus` values. The fields are packed in pin
        order and span as many CSR data words as required.

        The register independently reports the current observation state of every pin. Software
        can select pins in :attr:`DriveStatus.PENDING`, :attr:`DriveStatus.CONFIRMED`, or
        :attr:`DriveStatus.CONFLICT` by decoding the corresponding two-bit field.

        If ``pin_count`` is 8, then the register has the following fields:

        .. bitfield::
            :bits: 16

                [
                    { "name": "pin[0]", "bits": 2, "attr": "R" },
                    { "name": "pin[1]", "bits": 2, "attr": "R" },
                    { "name": "pin[2]", "bits": 2, "attr": "R" },
                    { "name": "pin[3]", "bits": 2, "attr": "R" },
                    { "name": "pin[4]", "bits": 2, "attr": "R" },
                    { "name": "pin[5]", "bits": 2, "attr": "R" },
                    { "name": "pin[6]", "bits": 2, "attr": "R" },
                    { "name": "pin[7]", "bits": 2, "attr": "R" },
                ]

        Parameters
        ----------
        pin_count : :class:`int`
            Number of GPIO pins.
        """
        def __init__(self, pin_count):
            super().__init__({
                "pin": [csr.Field(csr.action.R, DriveStatus) for _ in range(pin_count)],
            })

    class Conflict(csr.Register, access="rw"):
        """Latched drive conflict register.

        This :class:`csr.Register` contains an array of ``pin_count`` read/write-one-to-clear
        1-bit fields. A field is set when its pin enters the live :attr:`DriveStatus.CONFLICT`
        state and remains set after the line temporarily recovers. Writing ``1`` to a field clears
        it; writing ``0`` leaves it unchanged.

        The current, non-latched conflict state is available from :class:`Status`. This register
        preserves traceability of conflicts that were present earlier and may already have ended.

        If ``pin_count`` is 8, then the register has the following fields:

        .. bitfield::
            :bits: 8

                [
                    { "name": "pin[0]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[1]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[2]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[3]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[4]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[5]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[6]", "bits": 1, "attr": "RW1C" },
                    { "name": "pin[7]", "bits": 1, "attr": "RW1C" },
                ]

        Parameters
        ----------
        pin_count : :class:`int`
            Number of GPIO pins.
        """
        def __init__(self, pin_count):
            super().__init__({
                "pin": [csr.Field(csr.action.RW1C, unsigned(1)) for _ in range(pin_count)],
            })

    """GPIO peripheral.

    Parameters
    ----------
    pin_count : :class:`int`
        Number of GPIO pins.
    addr_width : :class:`int`
        CSR bus address width.
    data_width : :class:`int`
        CSR bus data width.
    input_stages : :class:`int`
        Number of synchronization stages between pin inputs and the :class:`~Peripheral.Input`
        register. Optional. Defaults to ``2``.
    observe_cycles : :class:`int`
        Number of synchronization clock cycles in the observation window for each new drive
        generation. A matching or mismatching synchronized sample is only accepted after this
        window. It must be greater than ``input_stages`` so that the new driven value has passed
        through the input synchronizer before judgement. Optional. Defaults to
        ``input_stages + 2``.

    Attributes
    ----------
    bus : :class:`csr.Interface`
        CSR bus interface providing access to registers.
    pins : :class:`list` of :class:`wiring.PureInterface` of :class:`PinSignature`
        GPIO pin interfaces.
    alt_mode : :class:`Signal`
        Indicates which members of the :attr:`Peripheral.pins` array are in alternate mode.

    Raises
    ------
    :exc:`TypeError`
        If ``pin_count`` is not a positive integer.
    :exc:`TypeError`
        If ``input_stages`` is not a non-negative integer.
    :exc:`TypeError`
        If ``observe_cycles`` is not a non-negative integer.
    :exc:`ValueError`
        If ``observe_cycles`` is not greater than ``input_stages``.
    """
    def __init__(self, *, pin_count, addr_width, data_width, input_stages=2,
                 observe_cycles=None):
        if not isinstance(pin_count, int) or pin_count <= 0:
            raise TypeError(f"Pin count must be a positive integer, not {pin_count!r}")
        if not isinstance(input_stages, int) or input_stages < 0:
            raise TypeError(f"Input stages must be a non-negative integer, not {input_stages!r}")
        if observe_cycles is None:
            observe_cycles = input_stages + 2
        if isinstance(observe_cycles, bool) or not isinstance(observe_cycles, int) or \
                observe_cycles < 0:
            raise TypeError(f"Observation cycles must be a non-negative integer, not "
                            f"{observe_cycles!r}")
        if observe_cycles <= input_stages:
            raise ValueError(f"Observation cycles must be greater than input stages "
                             f"{input_stages}, not {observe_cycles}")

        mode     = self.Mode(pin_count)
        input    = self.Input(pin_count)
        output   = self.Output(pin_count)
        setclr   = self.SetClr(pin_count)
        status   = self.Status(pin_count)
        conflict = self.Conflict(pin_count)

        def build_memory_map(address_width):
            builder = csr.Builder(addr_width=address_width, data_width=data_width)
            builder.add("Mode",     mode)
            builder.add("Input",    input)
            builder.add("Output",   output)
            builder.add("SetClr",   setclr)
            builder.add("Status",   status)
            builder.add("Conflict", conflict)
            return builder.as_memory_map()

        # The requested address width is a minimum. Adding observation registers can require more
        # address words than the four legacy registers; widen only the bus address width when the
        # map does not fit. Legacy register names and implicit addresses remain in their original
        # order and locations.
        bus_addr_width = addr_width
        while True:
            try:
                memory_map = build_memory_map(bus_addr_width)
            except ValueError as error:
                if "out of bounds" not in str(error):
                    raise
                bus_addr_width += 1
            else:
                break

        self._mode     = mode
        self._input    = input
        self._output   = output
        self._setclr   = setclr
        self._status   = status
        self._conflict = conflict

        self._bridge = csr.Bridge(memory_map)

        super().__init__({
            "bus":      In(csr.Signature(addr_width=bus_addr_width, data_width=data_width)),
            "pins":     Out(PinSignature()).array(pin_count),
            "alt_mode": Out(unsigned(pin_count)),
        })
        self.bus.memory_map = self._bridge.bus.memory_map

        self._pin_count      = pin_count
        self._input_stages   = input_stages
        self._observe_cycles = observe_cycles

    @property
    def pin_count(self):
        """Number of GPIO pins.

        Returns
        -------
        :class:`int`
        """
        return self._pin_count

    @property
    def input_stages(self):
        """Number of synchronization stages between pin inputs and the :class:`~Peripheral.Input`
        register.

        Returns
        -------
        :class:`int`
        """
        return self._input_stages

    @property
    def observe_cycles(self):
        """Configured observation window, in synchronization clock cycles.

        Returns
        -------
        :class:`int`
        """
        return self._observe_cycles

    def elaborate(self, platform):
        m = Module()
        m.submodules.bridge = self._bridge

        connect(m, flipped(self.bus), self._bridge.bus)

        for n, pin in enumerate(self.pins):
            pin_i_sync = pin.i
            for stage in range(self.input_stages):
                pin_i_sync_ff = Signal(reset_less=True, name=f"pin_{n}_i_sync_ff_{stage}")
                m.d.sync += pin_i_sync_ff.eq(pin_i_sync)
                pin_i_sync = pin_i_sync_ff
                del pin_i_sync_ff

            m.d.comb += self._input.f.pin[n].r_data.eq(pin_i_sync)

            with m.If(self._setclr.f.pin[n].set.w_stb & self._setclr.f.pin[n].set.w_data):
                m.d.comb += self._output.f.pin[n].set.eq(1)
            with m.If(self._setclr.f.pin[n].clr.w_stb & self._setclr.f.pin[n].clr.w_data):
                m.d.comb += self._output.f.pin[n].clr.eq(1)

            with m.Switch(self._mode.f.pin[n].data):
                with m.Case(PinMode.INPUT_ONLY):
                    m.d.comb += [
                        pin.o .eq(self._output.f.pin[n].data),
                        pin.oe.eq(0),
                    ]
                with m.Case(PinMode.PUSH_PULL):
                    m.d.comb += [
                        pin.o .eq(self._output.f.pin[n].data),
                        pin.oe.eq(1),
                    ]
                with m.Case(PinMode.OPEN_DRAIN):
                    m.d.comb += [
                        pin.o .eq(0),
                        pin.oe.eq(~self._output.f.pin[n].data),
                    ]
                with m.Case(PinMode.ALTERNATE):
                    m.d.comb += [
                        pin.o .eq(self._output.f.pin[n].data),
                        pin.oe.eq(0),
                    ]
                    m.d.comb += self.alt_mode[n].eq(1)

            self._elaborate_observation(m, n, pin, pin_i_sync)

        return m

    def _elaborate_observation(self, m, index, pin, synchronized_input):
        """Build the generation-aware observation logic for one pin.

        The eligibility and driven value are taken from the final pin waveform produced by the
        mode logic, not from the Mode or Output registers alone. Thus an input/alternate mode or
        an open-drain release immediately removes the pin from observation, while an open-drain
        pull-down is judged as driving ``0``.

        A change of either output enable or driven value starts a new generation. The timer is
        reset on that change, and a result is accepted only after ``observe_cycles``. Since the
        configured window is longer than the input synchronizer delay, a delayed sample matching
        the previous generation cannot confirm the current one.
        """
        active = Signal(name=f"pin_{index}_observe_active")
        driven_value = Signal(name=f"pin_{index}_observe_driven_value")
        m.d.comb += [
            active.eq(pin.oe),
            driven_value.eq(pin.o),
        ]

        previous_active = Signal(init=0, name=f"pin_{index}_observe_previous_active")
        previous_value = Signal(init=0, name=f"pin_{index}_observe_previous_value")
        generation_changed = Signal(name=f"pin_{index}_observe_generation_changed")
        m.d.comb += generation_changed.eq(
            (active != previous_active) | (driven_value != previous_value)
        )
        m.d.sync += [
            previous_active.eq(active),
            previous_value.eq(driven_value),
        ]

        deadline = self._observe_cycles
        elapsed = Signal(range(deadline + 1), name=f"pin_{index}_observe_elapsed")
        with m.If(generation_changed | ~active):
            m.d.sync += elapsed.eq(0)
        with m.Elif(elapsed < deadline):
            m.d.sync += elapsed.eq(elapsed + 1)

        window_elapsed = Signal(name=f"pin_{index}_observe_window_elapsed")
        m.d.comb += window_elapsed.eq(
            active & ~generation_changed & (elapsed == deadline)
        )

        matches = Signal(name=f"pin_{index}_observe_matches")
        m.d.comb += matches.eq(synchronized_input == driven_value)

        live_conflict = Signal(name=f"pin_{index}_observe_conflict_now")
        m.d.comb += live_conflict.eq(window_elapsed & ~matches)

        previous_conflict = Signal(init=0, name=f"pin_{index}_observe_previous_conflict")
        m.d.sync += previous_conflict.eq(live_conflict)
        conflict_onset = Signal(name=f"pin_{index}_observe_conflict_onset")
        m.d.comb += conflict_onset.eq(live_conflict & ~previous_conflict)
        m.d.comb += self._conflict.f.pin[index].set.eq(conflict_onset)

        status = Mux(
            ~active,
            DriveStatus.RELEASED,
            Mux(
                ~window_elapsed,
                DriveStatus.PENDING,
                Mux(matches, DriveStatus.CONFIRMED, DriveStatus.CONFLICT),
            ),
        )
        m.d.comb += self._status.f.pin[index].r_data.eq(status)
