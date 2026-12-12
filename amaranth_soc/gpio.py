from amaranth import *
from amaranth.lib import enum, wiring
from amaranth.lib.wiring import In, Out, flipped, connect
from amaranth.utils import ceil_log2

from . import csr


__all__ = ["PinMode", "PinSignature", "Peripheral"]

_OBS_STATE_IDLE      = 0
_OBS_STATE_PENDING   = 1
_OBS_STATE_CONFIRMED = 2
_OBS_STATE_CONFLICT  = 3


def _csr_resource_span(width, data_width):
    """Return the address span used by a ``width``-bit CSR register."""
    words = (width + data_width - 1) // data_width
    return 1 << ceil_log2(words)


def _csr_map_end(pin_count, data_width, *, include_observation):
    widths = [
        2 * pin_count,  # Mode
        pin_count,      # Input
        pin_count,      # Output
        2 * pin_count,  # SetClr
    ]
    if include_observation:
        widths.extend([pin_count, pin_count, pin_count])

    next_addr = 0
    for width in widths:
        span = _csr_resource_span(width, data_width)
        alignment = ceil_log2(span)
        aligned = (next_addr + (1 << alignment) - 1) & ~((1 << alignment) - 1)
        next_addr = aligned + span
    return next_addr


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
                    ("update",    Out(unsigned(1))),
                    ("next_data", Out(unsigned(1))),
                ))
                self._storage = Signal(unsigned(1))

            def elaborate(self, platform):
                m = Module()

                with m.If(self.set != self.clr):
                    m.d.sync += self._storage.eq(self.set)
                    m.d.comb += [
                        self.update.eq(1),
                        self.next_data.eq(self.set),
                    ]
                with m.Elif(self.port.w_stb):
                    m.d.sync += self._storage.eq(self.port.w_data)
                    m.d.comb += [
                        self.update.eq(1),
                        self.next_data.eq(self.port.w_data),
                    ]
                with m.Else():
                    m.d.comb += [
                        self.update.eq(0),
                        self.next_data.eq(self._storage),
                    ]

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

    class Pending(csr.Register, access="r"):
        """Pending-confirmation mask.

        Bit ``n`` is set while pin ``n`` has a current output round that has not yet been
        observed to match its synchronized input. The mask contains one bit per GPIO pin and
        therefore spans multiple CSR data words when ``pin_count`` exceeds ``data_width``.
        """
        def __init__(self, pin_count):
            super().__init__({
                "pin": csr.Field(csr.action.R, unsigned(pin_count)),
            })

    class Confirmed(csr.Register, access="r"):
        """Confirmed-match mask.

        Bit ``n`` is set when the current output round of active pin ``n`` has produced a
        synchronized readback equal to the level driven by that pin.
        """
        def __init__(self, pin_count):
            super().__init__({
                "pin": csr.Field(csr.action.R, unsigned(pin_count)),
            })

    class Conflict(csr.Register, access="rw"):
        """Timed-out conflict mask and write-one-to-clear acknowledgement.

        Reading the register returns one conflict bit per pin. A bit remains set after the
        configured observation time expires, including when the line temporarily matches again.
        Writing a ``1`` to a bit acknowledges that conflict and starts a fresh observation round
        using the pin's current mode and output setting.
        """
        class _FieldAction(csr.FieldAction):
            def __init__(self, pin_count):
                super().__init__(shape=unsigned(pin_count), access="rw", members=(
                    ("status", In(unsigned(pin_count))),
                    ("clear", Out(unsigned(pin_count))),
                ))

            def elaborate(self, platform):
                m = Module()
                m.d.comb += self.port.r_data.eq(self.status)
                m.d.comb += self.clear.eq(Mux(self.port.w_stb, self.port.w_data, 0))
                return m

        def __init__(self, pin_count):
            super().__init__({
                "pin": csr.Field(self._FieldAction, pin_count),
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
    confirm_timeout : :class:`int`
        Number of sync-clock cycles allowed for a newly started active output round to match its
        synchronized readback before its :class:`~Peripheral.Conflict` bit is set. Optional.
        Defaults to ``16``.
    observation_timeout : :class:`int`
        Alias for ``confirm_timeout``.

    Attributes
    ----------
    bus : :class:`csr.Interface`
        CSR bus interface providing access to registers.
    pins : :class:`list` of :class:`wiring.PureInterface` of :class:`PinSignature`
        GPIO pin interfaces.
    alt_mode : :class:`Signal`
        Indicates which members of the :attr:`Peripheral.pins` array are in alternate mode.
    observation_pending : :class:`Signal`
        Bit mask of pins whose current output round is still awaiting confirmation.
    observation_confirmed : :class:`Signal`
        Bit mask of pins whose current output round has been confirmed.
    observation_conflict : :class:`Signal`
        Bit mask of pins whose current output round exceeded the observation timeout.

    Raises
    ------
    :exc:`TypeError`
        If ``pin_count`` is not a positive integer.
    :exc:`TypeError`
        If ``input_stages`` is not a non-negative integer.
    :exc:`TypeError`
        If ``confirm_timeout`` is not a positive integer.
    """
    def __init__(self, *, pin_count, addr_width, data_width, input_stages=2,
                 confirm_timeout=16, observation_timeout=None):
        if not isinstance(pin_count, int) or pin_count <= 0:
            raise TypeError(f"Pin count must be a positive integer, not {pin_count!r}")
        if not isinstance(input_stages, int) or input_stages < 0:
            raise TypeError(f"Input stages must be a non-negative integer, not {input_stages!r}")
        if observation_timeout is not None:
            confirm_timeout = observation_timeout
        if (not isinstance(confirm_timeout, int) or isinstance(confirm_timeout, bool) or
                confirm_timeout <= 0):
            raise TypeError(
                "Confirmation timeout must be a positive integer, "
                f"not {confirm_timeout!r}"
            )

        regs = csr.Builder(addr_width=addr_width, data_width=data_width)

        self._mode   = regs.add("Mode",   self.Mode(pin_count))
        self._input  = regs.add("Input",  self.Input(pin_count))
        self._output = regs.add("Output", self.Output(pin_count))
        self._setclr = regs.add("SetClr", self.SetClr(pin_count))

        self._observation_csr = _csr_map_end(
            pin_count, data_width, include_observation=True
        ) <= (1 << addr_width)
        if self._observation_csr:
            self._pending   = regs.add("Pending",   self.Pending(pin_count))
            self._confirmed = regs.add("Confirmed", self.Confirmed(pin_count))
            self._conflict  = regs.add("Conflict",  self.Conflict(pin_count))
        else:
            self._pending   = None
            self._confirmed = None
            self._conflict  = None

        self._bridge = csr.Bridge(regs.as_memory_map())

        super().__init__({
            "bus":      In(csr.Signature(addr_width=addr_width, data_width=data_width)),
            "pins":     Out(PinSignature()).array(pin_count),
            "alt_mode": Out(unsigned(pin_count)),
            "observation_pending":   Out(unsigned(pin_count)),
            "observation_confirmed": Out(unsigned(pin_count)),
            "observation_conflict":  Out(unsigned(pin_count)),
        })
        self.bus.memory_map = self._bridge.bus.memory_map

        self._pin_count    = pin_count
        self._input_stages = input_stages
        self._confirm_timeout = confirm_timeout
        self._timeout_width = max(1, confirm_timeout.bit_length())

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
    def confirm_timeout(self):
        """Number of sync-clock cycles before an unconfirmed active round becomes a conflict."""
        return self._confirm_timeout

    @property
    def observation_csr(self):
        """Whether the Pending, Confirmed and Conflict CSR block fits in the configured map."""
        return self._observation_csr

    @property
    def pending(self):
        """Alias for :attr:`observation_pending`."""
        return self.observation_pending

    @property
    def confirmed(self):
        """Alias for :attr:`observation_confirmed`."""
        return self.observation_confirmed

    @property
    def conflict(self):
        """Alias for :attr:`observation_conflict`."""
        return self.observation_conflict

    def elaborate(self, platform):
        m = Module()
        m.submodules.bridge = self._bridge

        connect(m, flipped(self.bus), self._bridge.bus)

        obs_state = [
            Signal(2, init=_OBS_STATE_IDLE, name=f"gpio_obs_state_{n}")
            for n in range(self._pin_count)
        ]
        obs_age = [
            Signal(self._timeout_width, init=0, name=f"gpio_obs_age_{n}")
            for n in range(self._pin_count)
        ]

        if self._observation_csr:
            m.d.comb += [
                self._pending.f.pin.r_data.eq(self.observation_pending),
                self._confirmed.f.pin.r_data.eq(self.observation_confirmed),
                self._conflict.f.pin.status.eq(self.observation_conflict),
            ]
            conflict_clear = self._conflict.f.pin.clear
        else:
            conflict_clear = None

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

            output_action = self._output.f.pin[n]
            mode_action   = self._mode.f.pin[n]

            mode_now   = mode_action.data
            output_now = output_action.data
            write_event  = output_action.update
            write_target = output_action.next_data
            mode_write   = mode_action.port.w_stb
            mode_next    = mode_action.port.w_data

            reconfigure = write_event | mode_write
            new_mode   = Mux(mode_write, mode_next, mode_now)
            new_output = Mux(write_event, write_target, output_now)
            new_active = (
                (new_mode == PinMode.PUSH_PULL.value) |
                ((new_mode == PinMode.OPEN_DRAIN.value) & ~new_output)
            )

            state = obs_state[n]
            age   = obs_age[n]
            clear = conflict_clear[n] if conflict_clear is not None else Const(0)

            with m.If(clear):
                m.d.sync += [
                    state.eq(Mux(pin.oe, _OBS_STATE_PENDING, _OBS_STATE_IDLE)),
                    age.eq(0),
                ]
            with m.Elif(reconfigure):
                m.d.sync += [
                    state.eq(Mux(new_active, _OBS_STATE_PENDING, _OBS_STATE_IDLE)),
                    age.eq(0),
                ]
            with m.Elif(~pin.oe):
                m.d.sync += [state.eq(_OBS_STATE_IDLE), age.eq(0)]
            with m.Else():
                with m.Switch(state):
                    with m.Case(_OBS_STATE_IDLE):
                        m.d.sync += age.eq(0)

                    with m.Case(_OBS_STATE_PENDING):
                        m.d.sync += age.eq(age + 1)
                        with m.If(age >= self._input_stages):
                            with m.If(pin_i_sync == pin.o):
                                m.d.sync += state.eq(_OBS_STATE_CONFIRMED)
                            with m.Elif(age + 1 >= self._confirm_timeout):
                                m.d.sync += state.eq(_OBS_STATE_CONFLICT)

                    with m.Case(_OBS_STATE_CONFIRMED):
                        with m.If(pin_i_sync != pin.o):
                            m.d.sync += [state.eq(_OBS_STATE_PENDING), age.eq(0)]

                    with m.Case(_OBS_STATE_CONFLICT):
                        pass

            m.d.comb += [
                self.observation_pending[n].eq(
                    (state == _OBS_STATE_PENDING) & pin.oe
                ),
                self.observation_confirmed[n].eq(
                    (state == _OBS_STATE_CONFIRMED) & pin.oe
                ),
                self.observation_conflict[n].eq(
                    (state == _OBS_STATE_CONFLICT) & pin.oe
                ),
            ]

        return m
