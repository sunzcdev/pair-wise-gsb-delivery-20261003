"""
Region-segmented readback path.

The legacy ``retime_read_fanin`` option applies a single partitioned retiming
stage to *every* readable address, adding one cycle of response latency to the
whole map.  That is the right trade-off for a uniformly large readback fan-in,
but a design that contains a small group of short-path registers alongside one
large high-fan-in region pays the latency tax on the fast group too.

This module implements the segmented variant:

* Addresses inside a designated :class:`ReadPathRegion` (the slow/high-fan-in
  side) are decoded by a partitioned readback mux with a retiming cut, so the
  critical combinational path is substantially shorter than the monolithic
  mux.  Their responses have one extra cycle of latency.
* Every other read (the small/fast group, plus addresses that decode to an
  error) is served by the original zero-latency combinational mux.
* A small in-order response tracker merges the two latency classes.  It keeps
  data and error bound to the exact request that produced them and guarantees
  responses are delivered in request order, including adjacent fast/slow
  accesses and interleaved illegal addresses.  Its storage is a fixed-size
  register file whose depth is derived from the pipeline window -- never from
  the address span of unused regions.

The two legacy configurations (``retime_read_fanin=False`` all-fast and
``retime_read_fanin=True`` uniform one-cycle wait) are untouched.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional, Sequence, Tuple, Union

from systemrdl.node import RegNode
from systemrdl.walker import WalkerAction

from ..utils import clog2, SVInt
from .readback_mux_generator import (
    ReadbackMuxGenerator,
    RetimedReadbackMuxGenerator,
)

if TYPE_CHECKING:
    from ..exporter import DesignState


@dataclass(frozen=True)
class ReadPathRegion:
    """
    Inclusive byte-address range (relative to the exported addrmap base) that
    is served by the retimed slow read path.

    Parameters
    ----------
    addr_lo, addr_hi:
        Byte addresses, inclusive, in the same coordinate system used by the
        generated ``rd_mux_addr`` (i.e. ``node.raw_absolute_address -
        top.raw_absolute_address``).  The range should tightly enclose the
        high-fan-in register cluster so that partition storage does not scale
        with unrelated unused address space.
    latency:
        Extra response cycles introduced by the region.  Only ``1`` is
        supported by the current generator (one retiming stage).
    """

    addr_lo: int
    addr_hi: int
    latency: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.addr_lo, int) or not isinstance(self.addr_hi, int):
            raise TypeError("ReadPathRegion addresses must be integers")
        if self.addr_lo < 0 or self.addr_hi < self.addr_lo:
            raise ValueError(
                f"Invalid read path region [{self.addr_lo:#x}, {self.addr_hi:#x}]"
            )
        if self.latency != 1:
            raise ValueError(
                "Segmented read path currently supports exactly one retiming "
                "stage (latency=1); got "
                f"latency={self.latency} for region "
                f"[{self.addr_lo:#x}, {self.addr_hi:#x}]"
            )

    def contains(self, addr: int) -> bool:
        return self.addr_lo <= addr <= self.addr_hi

    @property
    def size(self) -> int:
        return self.addr_hi - self.addr_lo + 1


def normalize_region(
    region: Optional[Union[ReadPathRegion, Sequence[int], Tuple[int, int]]],
) -> Optional[ReadPathRegion]:
    """
    Accept either a :class:`ReadPathRegion`, a ``(lo, hi)`` pair, or ``None``.
    """
    if region is None:
        return None
    if isinstance(region, ReadPathRegion):
        return region
    if isinstance(region, (tuple, list)) and len(region) == 2:
        return ReadPathRegion(int(region[0]), int(region[1]))
    raise TypeError(
        "read_slow_region must be a ReadPathRegion, a (addr_lo, addr_hi) "
        f"tuple, or None; got {region!r}"
    )


class ReadPathPlan:
    """
    Resolved segmentation geometry for one export.
    """

    def __init__(self, ds: "DesignState", region: ReadPathRegion) -> None:
        self.ds = ds
        self.region = region

        max_addr = (1 << ds.addr_width) - 1
        if region.addr_hi > max_addr:
            ds.top_node.env.msg.fatal(
                f"read_slow_region upper address {region.addr_hi:#x} exceeds the "
                f"configured address width ({ds.addr_width} bits, max "
                f"{max_addr:#x})"
            )

        # Geometry of the region-relative address partition used by the slow
        # mux.  It is derived solely from the slow region's own span, so a
        # large unused hole elsewhere in the top map cannot grow the staging
        # arrays.
        data_width_bytes = ds.cpuif_data_width // 8
        unused_low = clog2(data_width_bytes)
        region_aw = max(clog2(region.size), unused_low + 1)
        relevant = region_aw - unused_low
        if relevant < 2:
            # Region is too small to benefit from a partition.  Widen the
            # partition address window to the full useful word range.
            region_aw = unused_low + 2
            relevant = 2
        self.slow_addr_width = region_aw
        self.slow_low_width = (relevant // 2) + unused_low
        self.slow_high_width = region_aw - self.slow_low_width
        if self.slow_high_width < 1:
            self.slow_high_width = 1
            self.slow_low_width = region_aw - 1
        self.slow_bin_depth = 1 << self.slow_high_width

        # Depth of the in-order response tracker.  The slow path has a single
        # pipeline stage and requests are accepted at most one per cycle, so
        # the merge window is tiny.  Round up to a power of two for simple
        # pointer arithmetic.  The depth is independent of the address map
        # size and of the number of declared-but-unused addresses.
        self.tracker_depth = 4
        self.tracker_addr_width = clog2(self.tracker_depth)

    def is_slow_addr(self, addr: int) -> bool:
        return self.region.contains(addr)

    def node_span(self, node: RegNode) -> Tuple[int, int]:
        """
        Return the inclusive top-relative byte span occupied by a register
        (including every element of a register array).

        The stride collection mirrors ``ReadbackMuxGenerator``:
        ``node.array_stride`` is the stride of the innermost dimension and the
        outer strides are derived by multiplying by the inner dimensions.
        """
        base = node.raw_absolute_address - self.ds.top_node.raw_absolute_address
        elem_size = int(node.size)
        dims = list(node.array_dimensions or [])
        if not dims:
            return int(base), int(base + elem_size - 1)

        strides = []
        current_stride = int(node.array_stride or elem_size)
        for dim in reversed(dims):
            strides.append(current_stride)
            current_stride *= int(dim)
        strides.reverse()

        extent = elem_size + sum(
            (int(dim) - 1) * stride for dim, stride in zip(dims, strides)
        )
        return int(base), int(base + extent - 1)

    def node_is_slow(self, node: RegNode) -> bool:
        lo, hi = self.node_span(node)
        rlo, rhi = self.region.addr_lo, self.region.addr_hi
        if lo >= rlo and hi <= rhi:
            return True
        if hi < rlo or lo > rhi:
            return False
        self.ds.top_node.env.msg.fatal(
            f"Register '{node.inst_name}' at [{lo:#x}, {hi:#x}] partially "
            f"overlaps read_slow_region [{rlo:#x}, {rhi:#x}]. "
            "A read_slow_region must fully contain whole registers/arrays."
        )
        return False  # pragma: no cover


class FastSegmentReadbackMuxGenerator(ReadbackMuxGenerator):
    """
    Emits the direct (zero-latency) readback mux for every readable register
    that is NOT assigned to the slow region.
    """

    def __init__(self, exp: "RegblockExporter", plan: ReadPathPlan) -> None:
        super().__init__(exp)
        self.plan = plan

    def enter_Reg(self, node: RegNode) -> Optional[WalkerAction]:  # type: ignore[override]
        if node.external:
            # External registers are handled by SegmentedExtReadbackMuxGenerator.
            return WalkerAction.SkipDescendants
        if self.plan.node_is_slow(node):
            return WalkerAction.SkipDescendants
        return super().enter_Reg(node)

    def enter_AddressableComponent(self, node):  # type: ignore[override]
        # Reuse array stride bookkeeping, but suppress external block emission.
        super().enter_AddressableComponent(node)
        if node.external and not isinstance(node, RegNode):
            return WalkerAction.SkipDescendants
        return WalkerAction.Continue

    def process_external_block(self, node) -> None:  # type: ignore[override]
        # External blocks are wired by a separate mux in the segmented template.
        return

    def get_readback_data_var(self, addr: str) -> str:  # type: ignore[override]
        return "readback_fast_data_var"


class SlowSegmentReadbackMuxGenerator(RetimedReadbackMuxGenerator):
    """
    Emits the partitioned, retimed readback mux for registers inside the slow
    region only.  Address partitioning is relative to the slow region base and
    uses the region-local geometry from :class:`ReadPathPlan`.
    """

    def __init__(self, exp: "RegblockExporter", plan: ReadPathPlan) -> None:
        super().__init__(exp)
        self.plan = plan
        self._region_base = plan.region.addr_lo

    def enter_Reg(self, node: RegNode) -> Optional[WalkerAction]:  # type: ignore[override]
        if node.external:
            return WalkerAction.SkipDescendants
        if not self.plan.node_is_slow(node):
            return WalkerAction.SkipDescendants
        return super().enter_Reg(node)

    def process_external_block(self, node) -> None:  # type: ignore[override]
        # External blocks are handled by SegmentedExtReadbackMuxGenerator.
        return

    def _rel_addr(self, addr: str) -> str:
        aw = self.plan.slow_addr_width
        base = self._region_base
        # Normalise the top-relative address expression into the region-local
        # window.  The cast keeps the expression width explicit.
        return (
            f"({aw}'(({addr}) - {base}))"
        )

    def get_addr_compare_conditional(self, addr: str) -> str:  # type: ignore[override]
        rel = self._rel_addr(addr)
        return f"seg_sl(seg_slow_addr) == seg_sl({rel})"

    def get_readback_data_var(self, addr: str) -> str:  # type: ignore[override]
        rel = self._rel_addr(addr)
        return f"slow_bin_var[seg_sh({rel})]"


class SegmentedExtReadbackMuxGenerator(ReadbackMuxGenerator):
    """
    Comb mux for external registers/blocks when the segmented read path is
    active.  External completions are governed by the existing external ack
    generator and are kept entirely separate from the internal tracker.
    """

    def get_readback_data_var(self, addr: str) -> str:  # type: ignore[override]
        return "readback_ext_data_var"

    def process_external_block(self, node) -> None:  # type: ignore[override]
        addr_lo = self._get_address_str(node)
        addr_hi = f"{addr_lo} + {SVInt(node.size - 1, self.exp.ds.addr_width)}"
        self.add_content(
            f"if((rd_mux_addr >= {addr_lo}) && (rd_mux_addr <= {addr_hi})) begin"
        )
        data = self.exp.hwif.get_external_rd_data(node)
        self.add_content(f"    readback_ext_data_var = {data};")
        self.add_content("end")

