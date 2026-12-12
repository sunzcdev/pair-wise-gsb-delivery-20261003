"""
Diagnostic signal provenance for optimization passes.

This module implements :class:`SignalProvenance`, an *observer* that records what
happens to the signals of a design while the optimization passes in
:mod:`pyrtl.passes` rewrite it. It answers the classic on-bench diagnostic
question: a signal that is visible in the unoptimized ("normal") export can no
longer be found by name in the optimized export - did it become another live
signal, a constant, or did it vanish entirely?

Typical use::

    prov = pyrtl.SignalProvenance()  # snapshot the unoptimized design
    optimized = pyrtl.optimize(update_working_block=False, observer=prov)

    fate = prov.lookup("permit")
    if fate.status == pyrtl.provenance.LIVE:
        # "permit" is now carried by fate.signal in the optimized block, and
        # that name also appears in exports (e.g. Verilog) of the block.
        ...
    elif fate.status == pyrtl.provenance.CONSTANT:
        # "permit" was folded to the constant fate.value.
        ...
    else:
        # "permit" was removed as unobservable dead logic.
        ...

The observer is completely passive: it never changes what the passes do, the
optimized circuit retains no extra wires or nets because a report was
requested, and when no ``observer`` is given the passes keep no extra data at
all. Because provenance is recorded *structurally* while each pass runs (not by
comparing simulation values), two signals that merely happen to carry the same
value in one test are never confused for sharing a source.

Observer protocol
-----------------
Optimization passes notify the observer through three methods (any object
implementing them can be used as an ``observer``):

* ``begin_block(block)`` - called once before the passes start rewriting
  ``block``. All subsequent notifications refer to wires of this block.
* ``alias(old_wire, new_wire)`` - ``old_wire`` was removed and its value is
  from now on carried by ``new_wire`` (which may be a
  :class:`Const<pyrtl.Const>`, meaning the signal was folded to a constant).
* ``mark_unobservable(wire)`` - ``wire`` was removed because nothing
  observable (an :class:`Output<pyrtl.Output>` or memory) depends on it.
"""

from pyrtl.core import working_block
from pyrtl.pyrtlexceptions import PyrtlError, PyrtlInternalError
from pyrtl.wire import Const, WireVector

#: Fate status: the signal still exists in the optimized block.
LIVE = "live"
#: Fate status: the signal was folded to a constant by optimization.
CONSTANT = "constant"
#: Fate status: the signal was removed because nothing observable uses it.
UNOBSERVABLE = "unobservable"

#: Format identifier of the dictionary returned by
#: :meth:`SignalProvenance.report`.
REPORT_FORMAT = "pyrtl-signal-provenance-v1"

# Sentinel fate for wires removed as unobservable dead logic. A plain object is
# used so it can never be confused with a wire name or a constant value.
_UNOBSERVABLE = object()


class _ConstFate:
    """Internal marker recording that a wire was folded to a constant."""

    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _Origin:
    """Internal record of one signal of the unoptimized (baseline) block."""

    __slots__ = ("index", "name", "bitwidth", "class_name")

    def __init__(self, index, name, bitwidth, class_name):
        self.index = index
        self.name = name
        self.bitwidth = bitwidth
        self.class_name = class_name


class SignalFate:
    """The resolved fate of one original (pre-optimization) signal.

    Instances are produced by :meth:`SignalProvenance.lookup` and
    :meth:`SignalProvenance.fates`; they are not constructed directly.
    """

    def __init__(self, origin, status, signal=None, value=None, bitwidth=None):
        self.origin = origin
        """Name of the original signal this fate describes."""
        self.status = status
        """One of ``"live"``, ``"constant"``, or ``"unobservable"``."""
        self.signal = signal
        """For ``"live"`` fates, the name of the wire in the optimized block
        that now carries the original signal's value."""
        self.value = value
        """For ``"constant"`` fates, the value the signal was folded to."""
        self.bitwidth = bitwidth
        """Bitwidth of the original signal."""

    @property
    def is_live(self):
        """``True`` if the signal is still observable in the optimized block."""
        return self.status == LIVE

    @property
    def is_constant(self):
        """``True`` if the signal was folded to a constant."""
        return self.status == CONSTANT

    @property
    def is_unobservable(self):
        """``True`` if the signal was removed as unobservable dead logic."""
        return self.status == UNOBSERVABLE

    def to_dict(self):
        """Return a JSON-serializable dictionary describing this fate."""
        if self.status == LIVE:
            return {"status": LIVE, "signal": self.signal}
        if self.status == CONSTANT:
            return {"status": CONSTANT, "value": self.value}
        return {"status": UNOBSERVABLE}

    def __eq__(self, other):
        if not isinstance(other, SignalFate):
            return NotImplemented
        return (
            self.origin == other.origin
            and self.status == other.status
            and self.signal == other.signal
            and self.value == other.value
        )

    def __repr__(self):
        if self.status == LIVE:
            return f'SignalFate("{self.origin}" is live at "{self.signal}")'
        if self.status == CONSTANT:
            return f'SignalFate("{self.origin}" is constant {self.value})'
        return f'SignalFate("{self.origin}" is unobservable)'


class BitFate:
    """The resolved fate of a single bit of an original signal.

    Instances are produced by :meth:`SignalProvenance.lookup_bit` and
    :meth:`SignalProvenance.bit_fates`. When a bus mixes variable and constant
    bits (for example through a :func:`concat<pyrtl.concat>` of a signal and a
    :class:`Const<pyrtl.Const>`), each bit independently resolves to a live
    source bit, a constant bit, or an unobservable position.
    """

    def __init__(self, origin, bit, status, signal=None, signal_bit=None, value=None):
        self.origin = origin
        """Name of the original signal this bit belongs to."""
        self.bit = bit
        """Index of the queried bit in the original signal."""
        self.status = status
        """One of ``"live"``, ``"constant"``, or ``"unobservable"``."""
        self.signal = signal
        """For ``"live"`` fates, the name of the wire in the optimized block
        carrying this bit."""
        self.signal_bit = signal_bit
        """For ``"live"`` fates, the bit index within :attr:`signal`."""
        self.value = value
        """For ``"constant"`` fates, the value (0 or 1) of this bit."""

    def to_dict(self):
        """Return a JSON-serializable dictionary describing this bit fate."""
        entry = {"bit": self.bit, "status": self.status}
        if self.status == LIVE:
            entry["signal"] = self.signal
            entry["signal_bit"] = self.signal_bit
        elif self.status == CONSTANT:
            entry["value"] = self.value
        return entry

    def __eq__(self, other):
        if not isinstance(other, BitFate):
            return NotImplemented
        return (
            self.origin == other.origin
            and self.bit == other.bit
            and self.status == other.status
            and self.signal == other.signal
            and self.signal_bit == other.signal_bit
            and self.value == other.value
        )

    def __repr__(self):
        where = f"{self.origin}[{self.bit}]"
        if self.status == LIVE:
            return f'BitFate({where} is live at "{self.signal}"[{self.signal_bit}])'
        if self.status == CONSTANT:
            return f"BitFate({where} is constant {self.value})"
        return f"BitFate({where} is unobservable)"


class SignalProvenance:
    """Tracks what optimization passes do to the signals of a design.

    Create a ``SignalProvenance`` from the *unoptimized* block (the same
    design a "normal" export would be generated from), then pass it as
    ``observer`` to :func:`pyrtl.optimize` (or to the individual passes
    :func:`pyrtl.constant_propagation` and
    :func:`pyrtl.common_subexp_elimination`). Afterwards, every original
    signal can be located with :meth:`lookup`:

    * ``live`` - the signal is still observable; :attr:`SignalFate.signal`
      names the wire in the optimized block (and in exports generated from
      it) that now carries the value. Two original signals that were merged
      onto one actual wire each keep their own entry pointing at that wire.
    * ``constant`` - the signal was folded to a constant value.
    * ``unobservable`` - the signal was removed because nothing observable
      depended on it.

    Original signals are identified by name and by a deterministic positional
    index (see :meth:`report`), so the identifiers stay interpretable across
    generated renames and across consecutive optimization runs on the same
    block. Provenance can be tracked through any number of consecutive
    observed passes; applying an *unobserved* transform (one without
    ``observer`` support, such as :func:`pyrtl.synthesize`) invalidates the
    mapping.

    :param block: The unoptimized block to snapshot (defaults to the
        :ref:`working_block`).
    :param observe: Optional iterable of signal names (or
        :class:`WireVectors<pyrtl.WireVector>`) restricting which original
        signals are tracked. The record kept by the provenance (and the size
        of :meth:`report`) grows with this requested observation scope rather
        than with the size of the design. Defaults to observing every signal.
    """

    def __init__(self, block=None, observe=None):
        block = working_block(block)
        self._origins = {}
        for index, wire in enumerate(
            sorted(block.wirevector_set, key=lambda w: w.name)
        ):
            self._origins[wire.name] = _Origin(
                index, wire.name, len(wire), type(wire).__name__
            )
        if observe is None:
            self._scope = frozenset(self._origins)
        else:
            if isinstance(observe, (str, WireVector)):
                observe = [observe]
            scope = set()
            for entry in observe:
                name = entry.name if isinstance(entry, WireVector) else str(entry)
                if name not in self._origins:
                    msg = f'Cannot observe "{name}": no such signal in the block'
                    raise PyrtlError(msg)
                scope.add(name)
            self._scope = frozenset(scope)
        # Names whose fates are recorded: the requested scope, plus the
        # closure of alias targets (needed to resolve chains of rewrites).
        self._tracked = set(self._scope)
        # Maps a wire name to its fate: another wire's name (str), a
        # _ConstFate, or the _UNOBSERVABLE sentinel.
        self._fates = {}
        # The block currently being optimized, set by begin_block().
        self._block = None

    # ------------------------------------------------------------------
    # Observer protocol, called by the optimization passes.
    # ------------------------------------------------------------------

    def begin_block(self, block):
        """Record the block that subsequent fate notifications refer to."""
        self._block = block

    def alias(self, old_wire, new_wire):
        """Record that ``old_wire``'s value is now carried by ``new_wire``."""
        old_name = old_wire.name
        if old_name not in self._tracked or old_name in self._fates:
            return
        if isinstance(new_wire, Const):
            self._fates[old_name] = _ConstFate(new_wire.val)
        elif new_wire.name != old_name:
            self._fates[old_name] = new_wire.name
            self._tracked.add(new_wire.name)

    def mark_unobservable(self, wire):
        """Record that ``wire`` was removed as unobservable dead logic."""
        name = wire.name
        if name in self._tracked and name not in self._fates:
            self._fates[name] = _UNOBSERVABLE

    # ------------------------------------------------------------------
    # Queries.
    # ------------------------------------------------------------------

    @property
    def observed_signals(self):
        """Names of the observed original signals, in deterministic order."""
        return [o.name for o in self._ordered_origins()]

    def lookup(self, signal):
        """Resolve the fate of an original signal.

        :param signal: Name (or :class:`WireVector<pyrtl.WireVector>`) of a
            signal of the block this provenance was created from.
        :return: A :class:`SignalFate`.
        """
        name = self._origin_name(signal)
        origin = self._origins[name]
        status, payload = self._resolve(name)
        if status == LIVE:
            block = self._block
            if block is not None and payload not in block.wirevector_by_name:
                msg = (
                    f'Signal "{name}" is expected to map to "{payload}", which '
                    "is not present in the optimized block; a transform "
                    "without observer support may have been applied"
                )
                raise PyrtlError(msg)
            return SignalFate(name, LIVE, signal=payload, bitwidth=origin.bitwidth)
        if status == CONSTANT:
            return SignalFate(
                name, CONSTANT, value=payload, bitwidth=origin.bitwidth
            )
        return SignalFate(name, UNOBSERVABLE, bitwidth=origin.bitwidth)

    def lookup_bit(self, signal, bit):
        """Resolve the fate of one bit of an original signal.

        For signals that are still live, transparent glue (wire, slice, and
        concat nets) in the optimized block is followed so that, for a bus
        mixing variable and constant bits, each bit resolves to the actual
        source bit being observed.

        :param signal: Name (or :class:`WireVector<pyrtl.WireVector>`) of the
            original signal.
        :param bit: Bit index within the original signal.
        :return: A :class:`BitFate`.
        """
        name = self._origin_name(signal)
        origin = self._origins[name]
        if not 0 <= bit < origin.bitwidth:
            msg = (
                f"Bit index {bit} is out of range for "
                f'{origin.bitwidth}-bit signal "{name}"'
            )
            raise PyrtlError(msg)
        status, payload = self._resolve(name)
        if status == UNOBSERVABLE:
            return BitFate(name, bit, UNOBSERVABLE)
        if status == CONSTANT:
            return BitFate(name, bit, CONSTANT, value=(payload >> bit) & 1)
        if self._block is None:
            return BitFate(name, bit, LIVE, signal=payload, signal_bit=bit)
        return self._trace_live_bit(name, bit, payload)

    def bit_fates(self, signal):
        """Return the :class:`BitFate` of every bit of an original signal."""
        name = self._origin_name(signal)
        return [
            self.lookup_bit(name, bit)
            for bit in range(self._origins[name].bitwidth)
        ]

    def fates(self):
        """Return a dict mapping each observed original signal name to its
        :class:`SignalFate`."""
        return {name: self.lookup(name) for name in self.observed_signals}

    def inspect(self, sim, signal):
        """Inspect an original signal's value in a simulation of the
        *optimized* block, using the original signal name.

        This keeps pre-optimization observation code (which refers to signals
        by their original names) working after optimization: live signals are
        read from the wire that now carries them, constants are returned
        directly, and unobservable signals raise :class:`PyrtlError`.

        :param sim: A simulation (anything with an ``inspect(name)`` method,
            such as :class:`Simulation<pyrtl.Simulation>`) of the optimized
            block.
        :param signal: Name (or :class:`WireVector<pyrtl.WireVector>`) of the
            original signal.
        :return: The integer value of the signal in the current cycle.
        """
        fate = self.lookup(signal)
        if fate.status == CONSTANT:
            return fate.value
        if fate.status == UNOBSERVABLE:
            msg = (
                f'Signal "{fate.origin}" was removed by optimization and is '
                "unobservable"
            )
            raise PyrtlError(msg)
        return sim.inspect(fate.signal)

    def report(self, include_bits=False):
        """Return a JSON-serializable diagnostic report.

        The report maps every observed original signal to its fate. Live
        fates reference wires by their current names in the optimized block,
        so they can be matched independently against exports (such as
        :func:`pyrtl.output_to_verilog`) generated from that block. Only the
        requested observation scope is included, so the report grows with the
        scope rather than with the size of the design.

        :param include_bits: Also include a per-bit breakdown (see
            :meth:`lookup_bit`) for every observed signal.
        :return: A JSON-serializable dictionary.
        """
        origins = []
        fates = {}
        for origin in self._ordered_origins():
            origins.append(
                {
                    "id": origin.name,
                    "index": origin.index,
                    "bitwidth": origin.bitwidth,
                    "class": origin.class_name,
                }
            )
            entry = self.lookup(origin.name).to_dict()
            if include_bits:
                entry["bits"] = [
                    self.lookup_bit(origin.name, bit).to_dict()
                    for bit in range(origin.bitwidth)
                ]
            fates[origin.name] = entry
        return {
            "format": REPORT_FORMAT,
            "origins": origins,
            "fates": fates,
        }

    # ------------------------------------------------------------------
    # Internals.
    # ------------------------------------------------------------------

    def _ordered_origins(self):
        return sorted(
            (self._origins[name] for name in self._scope),
            key=lambda origin: origin.index,
        )

    def _origin_name(self, signal):
        name = signal.name if isinstance(signal, WireVector) else str(signal)
        if name not in self._origins:
            msg = (
                f'"{name}" is not a signal of the block this SignalProvenance '
                "was created from"
            )
            raise PyrtlError(msg)
        if name not in self._scope:
            msg = (
                f'"{name}" is outside the observed scope of this '
                "SignalProvenance"
            )
            raise PyrtlError(msg)
        return name

    def _resolve(self, name):
        """Follow the recorded fate chain for ``name``.

        :return: ``(status, payload)`` where payload is the final live wire
            name, the constant value, or ``None`` for unobservable signals.
        """
        seen = set()
        while name in self._fates:
            fate = self._fates[name]
            if fate is _UNOBSERVABLE:
                return UNOBSERVABLE, None
            if isinstance(fate, _ConstFate):
                return CONSTANT, fate.value
            if name in seen:  # pragma: no cover - defensive
                msg = f'Circular alias chain involving "{name}"'
                raise PyrtlInternalError(msg)
            seen.add(name)
            name = fate
        return LIVE, name

    def _trace_live_bit(self, origin, bit, signal):
        """Trace a live bit through transparent glue nets in the optimized
        block (wire, slice, and concat nets) to the actual source bit."""
        block = self._block
        src_dict, _ = block.net_connections()
        name = signal
        seen = set()
        while True:
            if name in self._fates:
                # Defensive: a wire with a recorded fate should not still be
                # in the block, but resolve it if one is encountered.
                status, payload = self._resolve(name)
                if status == CONSTANT:
                    return BitFate(
                        origin, bit, CONSTANT, value=(payload >> bit) & 1
                    )
                if status == UNOBSERVABLE:
                    return BitFate(origin, bit, UNOBSERVABLE)
                name = payload
                continue
            if name in seen:  # pragma: no cover - defensive
                msg = f'Circular logic involving "{name}"'
                raise PyrtlInternalError(msg)
            seen.add(name)
            wire = block.wirevector_by_name.get(name)
            if wire is None:  # pragma: no cover - defensive
                msg = (
                    f'Wire "{name}" is not present in the optimized block; a '
                    "transform without observer support may have been applied"
                )
                raise PyrtlError(msg)
            net = src_dict.get(wire)
            if net is None or net.op not in "wsc":
                return BitFate(origin, bit, LIVE, signal=name, signal_bit=bit)
            if net.op == "w":
                src = net.args[0]
            elif net.op == "s":
                src = net.args[0]
                bit = net.op_param[bit]
            else:  # net.op == "c": find the argument covering this bit.
                src = None
                for arg in reversed(net.args):
                    if bit < len(arg):
                        src = arg
                        break
                    bit -= len(arg)
                if src is None:  # pragma: no cover - defensive
                    msg = f"Malformed concat net driving {name}"
                    raise PyrtlInternalError(msg)
            if isinstance(src, Const):
                return BitFate(
                    origin, bit, CONSTANT, value=(src.val >> bit) & 1
                )
            name = src.name
