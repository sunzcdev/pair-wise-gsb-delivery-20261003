import inspect
from typing import Any, Generic, List, Optional, Sequence, Type, TypeVar

from gateforge.core import CompileCtx, Dimensions, InputOutputTypeTag, Net, Port, RawExpression, \
    NetProxy, ParseException, Reg, TypeTag, Wire
from gateforge.dsl import cond, const, namespace, wire

TBus = TypeVar("TBus", bound="Bus")
TInterface = TypeVar("TInterface", bound="Interface")


class Bus(Generic[TBus]):

    @classmethod
    def Create(cls: Type[TBus], **kwargs: NetProxy) -> TBus:
        """Factory function for object instantiation. Expects all the member nets as keyword
        arguments. Note that `__init__()` method is not called. Use `Construct()` method if
        implementing constructor.

        :param kwargs: Fields of the bus instance.
        :return:
        """
        return cls._Create(**kwargs) # type: ignore


    @classmethod
    def CreateDefault(cls: Type[TBus], **kwargs: NetProxy) -> TBus:
        """Factory function for object instantiation. May override some member nets by keyword
        arguments. Note that `__init__()` method is not called. Use `ConstructDefault()` method if
        implementing constructor.

        :param kwargs: Fields of the bus instance.
        :return:
        """
        return cls._Create(_isDefault=True, **kwargs) # type: ignore


    def Adjacent(self):
        annotations = inspect.get_annotations(type(self))
        values = dict()
        for name, netCls in annotations.items():
            if not Bus._IsNetMember(netCls):
                continue
            value = getattr(self, name)
            if value.isOutput:
                adj = value.src.input
            else:
                adj = value.src.output
            values[name] = adj
        return super(Interface, type(self))._Create(_isAdjacent=True, **values)


    def Assign(self, **kwargs: RawExpression):
        """
        Perform assignment on the specified bus nets. Assignment direction depends on bus nets
        declared direction.
        """
        for name, value in kwargs.items():
            if not hasattr(self, name):
                raise ParseException(f"No bus net `{name}`")
            net = getattr(self, name)
            if net.isOutput:
                net.assign(value, frameDepth=1)
            else:
                value.assign(net, frameDepth=1) # type: ignore


    def Construct(self, **kwargs: NetProxy):
        return self._Construct(**kwargs) # type: ignore


    def ConstructDefault(self, **kwargs: NetProxy):
        return self._Construct(_isDefault=True, **kwargs) # type: ignore


    @classmethod
    def _Create(cls: Type[TBus], *, _isAdjacent: bool = False,  _isDefault: bool = False,
                _frameDepth: int = 1, **kwargs: NetProxy) -> TBus:
        bus = cls.__new__(cls)
        bus._Construct(_isAdjacent=_isAdjacent, _isDefault=_isDefault, _frameDepth=_frameDepth + 1,
                       **kwargs)
        return bus


    def _Construct(self, *, _isAdjacent: bool = False, _isDefault: bool = False,
                   _frameDepth: int = 1, **kwargs: NetProxy):
        if _isAdjacent and _isDefault:
            raise Exception("Adjacent and default flags cannot be set simultaneously")
        annotations = inspect.get_annotations(type(self))
        for name, tag in annotations.items():
            if not Bus._IsNetMember(tag):
                continue
            value: Net
            if name not in kwargs:
                if _isDefault:
                    net = tag.cls(dims=tag.dims,
                                  isReg=tag.cls is Reg, name=name, frameDepth=_frameDepth + 1)
                    value = net.output if tag.isOutput else net.input
                    setattr(self, name, value)
                    continue
                raise ParseException(f"Bus net `{name}` has not been specified")
            value = kwargs[name]
            if isinstance(value, Port):
                value = value.output if value.isOutput else value.input
            if not isinstance(value, NetProxy):
                raise ParseException(
                    f"`NetProxy` or `Port` instance expected for net `{name}`, has `{type(value).__name__}")
            if tag.cls is not Reg and value.isReg:
                raise ParseException(f"Expected `Wire` for net `{name}`, has `Reg`")
            if tag.cls is Reg and not value.isReg:
                raise ParseException(f"Expected `Reg` for net `{name}`, has `Wire`")
            if not _isAdjacent and tag.isOutput != value.isOutput:
                raise ParseException(f"Net `{name}` direction mismatch")
            if _isAdjacent and tag.isOutput == value.isOutput:
                raise Exception(f"Unexpected adjacent direction for net `{name}`")
            if tag.dims is not None and not Dimensions.MatchAny(tag.dims, value.dims):
                raise ParseException(
                    f"Unexpected shape for net `{name}`: "
                    f"{Dimensions.StrAny(value.dims)} != {Dimensions.StrAny(tag.dims)}")
            setattr(self, name, value)
            if value.initialName is None:
                value.SetName(f"{name}")

        for name in kwargs.keys():
            if name not in annotations:
                raise ParseException(f"Specified net `{name}` not present in tne bus class annotations")


    @staticmethod
    def _IsNetMember(annotation):
        return isinstance(annotation, InputOutputTypeTag)


class Interface(Bus[TInterface]):
    internal: TInterface
    external: TInterface


    @classmethod
    def Create(cls: Type[TInterface], **kwargs: NetProxy) -> TInterface:
        iface = super(Interface, cls)._Create(**kwargs) # type: ignore
        iface.internal = iface
        iface.external = iface.Adjacent()
        return iface


    @classmethod
    def CreateDefault(cls: Type[TInterface], **kwargs: NetProxy) -> TInterface:
        iface = super(Interface, cls)._Create(_isDefault=True, **kwargs) # type: ignore
        iface.internal = iface
        iface.external = iface.Adjacent()
        return iface


    def Construct(self, **kwargs: NetProxy):
        super()._Construct(**kwargs) # type: ignore
        self.internal = self # type: ignore
        self.external = self.Adjacent()


    def ConstructDefault(self, **kwargs: NetProxy):
        super()._Construct(_isDefault=True, **kwargs) # type: ignore
        self.internal = self # type: ignore
        self.external = self.Adjacent()


def ConstructNets(obj: Any):
    """Construct all non-initialized annotated Net class members in the specified object. Field name
    is used as net name. Active namespaces affect names as usual.

    :param obj: Object which has some members annotated with `Reg` or `Wire` types. They are
    constructed if the object does not currently have such attribute. Size specification is taken
    into account as well.
    """

    annotations = inspect.get_annotations(type(obj))
    allowedTypes = [Wire, Reg]
    for name, netCls in annotations.items():
        tag = TypeTag.CheckAnnotation(netCls, allowedTypes)
        if tag is None:
            continue
        if hasattr(obj, name):
            continue
        net = tag.cls(dims=tag.dims, isReg=tag.cls is Reg, name=name, frameDepth=1)
        setattr(obj, name, net)


class Mux:
    """Parametrizable multiplexer with a stable, public selection encoding.

    The component drives one selected physical input position onto a single output. It is purely
    combinational (continuous assignments only), so switching between legal positions has no fixed
    latency and a genuinely connected input keeps its ordinary response time.

    The public selection encoding is zero-based and identical across every configuration: position
    ``i`` is selected by ``SEL == i`` for all board variants. The selector width is derived from the
    number of *nominal* positions (at least one bit), so a narrow board keeps the same meaning for
    the values it has in common with a wider one.

    A selection is classified by ``STATUS`` into three mutually exclusive, observable cases:

    * ``STATUS_VALID`` (``0``): the selector addresses an enabled, in-range position. ``OUT``
      carries that position's genuine value, which may itself be zero. A real business zero is
      therefore never confused with an inaccessible position.
    * ``STATUS_CLOSED`` (``1``): the selector addresses a nominal position which is explicitly
      disabled. ``OUT`` is driven to an unknown level; no storage backs this position.
    * ``STATUS_INVALID`` (``2``): the selector addresses a position beyond the nominal physical
      range (e.g. value ``3`` on a three-position board whose selector is two bits wide). ``OUT`` is
      driven to an unknown level.

    ``VALID`` is a convenience bit which is high only for ``STATUS_VALID``.

    Only actually enabled positions allocate storage: the compact input array is sized to the
    number of effective elements, so a disabled position has no corresponding storage and the
    generated resources grow with the effective element count rather than the nominal one.

    :param size: Number of nominal positions (physical range is ``0 .. size - 1``).
    :param inputSize: Bit width of each input element and of ``OUT``.
    :param enables: Optional sequence of booleans, one per nominal position (length ``size``).
        ``False`` marks a position as explicitly closed. A closed position has no storage element
        and is reported as ``STATUS_CLOSED``. Defaults to every position enabled.
    :param name: Optional base name used for the generated nets/ports. Repeated default-named
        instances in one upper module are kept independent automatically; pass an explicit name to
        control the public prefix.
    :param makePorts: When true the component nets become module ports of the enclosing module. The
        ports must be claimed before the internal logic is wired, so this is a construction-time
        option.
    """

    # Status encoding of the currently selected position.
    STATUS_VALID = 0
    STATUS_CLOSED = 1
    STATUS_INVALID = 2
    # Number of bits of the status output.
    STATUS_WIDTH = 2

    # Number of nominal selectable positions.
    size: int
    # Bit width of each input element and of the output.
    inputSize: int
    # Selector width, wide enough to address every nominal position, at least one bit.
    selectSize: int
    # Positions which are physically present and enabled, in ascending position order.
    activePositions: List[int]
    # Compact packed input array: one storage element per enabled position.
    inputs: Net
    # Public selection input, shared encoding across configurations.
    select: Net
    # Selected data output.
    output: Net
    # High only while the selection addresses an enabled, in-range position.
    valid: Net
    # Three-state classification of the selection (valid / closed / invalid).
    status: Net


    @staticmethod
    def GetSelectSize(size: int) -> int:
        """Selector width required to address ``size`` nominal positions.

        Always at least one bit so that a single-position device still exposes a real, one-bit
        public selection port with the same encoding as wider devices.

        :param size: Number of nominal positions.
        :return: Selector bit width.
        """
        if size <= 0:
            raise ParseException(f"Mux size should be positive, has `{size}`")
        return max(1, (size - 1).bit_length())


    def __init__(self, size: int, inputSize: int = 1,
                 enables: Optional[Sequence[bool]] = None, name: Optional[str] = None,
                 makePorts: bool = False):
        if size <= 0:
            raise ParseException(f"Mux size should be positive, has `{size}`")
        if inputSize <= 0:
            raise ParseException(f"Mux input size should be positive, has `{inputSize}`")

        self.size = size
        self.inputSize = inputSize
        self.selectSize = Mux.GetSelectSize(size)

        if enables is None:
            activePositions = list(range(size))
        else:
            if len(enables) != size:
                raise ParseException(
                    f"Mux enables length `{len(enables)}` does not match size `{size}`")
            activePositions = [i for i, enabled in enumerate(enables) if enabled]
            if len(activePositions) == 0:
                raise ParseException("Mux must have at least one enabled position")
        self.activePositions = activePositions
        # Nominal in-range positions which are explicitly closed.
        self._closedPositions = [i for i in range(size) if i not in activePositions]

        # Each instance lives in its own namespace so that repeated instantiations keep independent
        # physical positions even when the same public base name is reused.
        baseName = name if name is not None else "Mux"
        uniqueName = CompileCtx.Current().GenerateUniqueNamespace(baseName)

        with namespace(uniqueName):
            # Compact storage: one element per effective (enabled) position. A packed (rather than
            # unpacked) array keeps the generated module synthesizable by common open-source
            # toolchains while still allocating exactly one element per effective position.
            self.inputs = wire("IN", len(activePositions), inputSize).input
            self.select = wire("SEL", self.selectSize).input
            self.output = wire("OUT", inputSize).output
            self.valid = wire("VALID").output
            self.status = wire("STATUS", Mux.STATUS_WIDTH).output

            # Ports have to be claimed before any assignment wires the underlying nets.
            if makePorts:
                self.MakePorts()

            self._Build()


    def MakePorts(self) -> "Mux":
        """Expose the selector nets as module ports and return this instance.

        Must be called before the internal logic is wired (the constructor does so automatically
        when ``makePorts=True``). The compact input array, selector, output, validity bit and status
        become the enclosing module interface. The public net names are stable across
        configurations (only the compact array length changes with the number of effective
        positions), so narrow and wide devices share the same selection meaning.
        """
        self.inputs = self.inputs.port
        self.select = self.select.port
        self.output = self.output.port
        self.valid = self.valid.port
        self.status = self.status.port
        return self


    def _SelectionEquals(self, position: int) -> RawExpression:
        return self.select == const(position, self.selectSize)


    def _Build(self):
        unknown = const(f"{self.inputSize}'bx")

        # Output: priority conditional chain over the compact storage. The mapping from the public
        # position number to the compact storage index is resolved at generation time. Any value not
        # matching an enabled position falls through to an unknown level rather than a real zero.
        result: RawExpression = unknown
        for storageIndex in range(len(self.activePositions) - 1, -1, -1):
            position = self.activePositions[storageIndex]
            result = cond(self._SelectionEquals(position), self.inputs[storageIndex], result)
        self.output <<= result

        # Valid: asserted only when the selection lands on an enabled, in-range position.
        validExpr: RawExpression = const(False)
        for position in self.activePositions:
            validExpr = self._SelectionEquals(position) | validExpr
        self.valid <<= validExpr

        # Closed: selection lands on a nominal position which is explicitly disabled.
        closedExpr: RawExpression = const(False)
        for position in self._closedPositions:
            closedExpr = self._SelectionEquals(position) | closedExpr

        # Status: a three-way classification, so a genuine zero (valid), a physically missing
        # position (invalid) and an explicitly closed position are all distinguishable.
        statusExpr: RawExpression = cond(
            validExpr, const(Mux.STATUS_VALID, Mux.STATUS_WIDTH),
            cond(closedExpr, const(Mux.STATUS_CLOSED, Mux.STATUS_WIDTH),
                 const(Mux.STATUS_INVALID, Mux.STATUS_WIDTH)))
        self.status <<= statusExpr

