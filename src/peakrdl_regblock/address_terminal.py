"""
Compact address-terminal map for sparse register arrays.

The SystemRDL description can place the concrete members of a multi-dimensional
array at widely spaced addresses (for example a ``reg[2][3]`` with a 32-byte
stride whose six members land at byte offsets 32..192, followed by an
independent register at 256).  The slots in between are unallocated but, when
empty reads return zero, are indistinguishable from a legal member that
happens to reset to zero if only the bus data is inspected.

This module builds a *member-indexed* description of every concrete address
terminal:

* the array's real zero-based indices (``row``/``col`` for a 2-D array);
* the actual relative byte offset selected on the bus;
* the static software read/write qualification and the per-access
  qualification;
* the meaning of every unallocated interval (ordinary inter-column slot,
  cross-row slot, gap before a later independent object, or outside the
  implemented map);
* the later independent register, kept as its own class.

The rendered RTL uses comparator branches over the declared members and
interval bounds.  Its size therefore scales with the number of real members,
never with the capacity of the (possibly enlarged) logical address space.

A small published-result snapshot in the generated module retains the tuple,
data and error attribution of the most recently *accepted* bus result.  A later
address selection only changes the combinational ``address_terminal`` view; it
cannot rewrite the already published tuple until another transfer is accepted.
"""

from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from .utils import clog2
from .sv_int import SVInt

if TYPE_CHECKING:
    from .exporter import RegblockExporter

# Terminal classes encoded as 3-bit values in the generated RTL so the tuple
# can be inspected (in simulation or via the Python map) without walking the
# decoder's nested array loops.
CLASS_ARRAY_MEMBER = "AT_CLASS_ARRAY_MEMBER"
CLASS_STANDALONE = "AT_CLASS_STANDALONE"
CLASS_ARRAY_GAP = "AT_CLASS_ARRAY_GAP"
CLASS_ROW_GAP = "AT_CLASS_ROW_GAP"
CLASS_OBJECT_GAP = "AT_CLASS_OBJECT_GAP"
CLASS_OUTSIDE = "AT_CLASS_OUTSIDE"

_CLASS_SV_VALUE = {
    CLASS_ARRAY_MEMBER: "3'd1",
    CLASS_STANDALONE: "3'd2",
    CLASS_ARRAY_GAP: "3'd3",
    CLASS_ROW_GAP: "3'd4",
    CLASS_OBJECT_GAP: "3'd5",
    CLASS_OUTSIDE: "3'd6",
}

# Order used when emitting the class localparams.
_CLASS_ORDER = [
    CLASS_ARRAY_MEMBER,
    CLASS_STANDALONE,
    CLASS_ARRAY_GAP,
    CLASS_ROW_GAP,
    CLASS_OBJECT_GAP,
    CLASS_OUTSIDE,
]


class AddressTerminalMap:
    """
    Member-indexed terminal description and SystemVerilog renderer.

    The map contains one entry per concrete register sub-word decoder terminal
    (a wide register with ``regwidth > accesswidth`` contributes one entry per
    accessed sub-word, mirroring :class:`AddressDecode`).  Unallocated
    intervals are derived as gap segments between the occupied terminal
    ranges.  No per-address storage or table covering the logical map is
    created.
    """

    def __init__(self, exp: "RegblockExporter") -> None:
        self.exp = exp
        self.top_node = exp.ds.top_node
        self.addr_width = exp.ds.addr_width
        self.data_width = exp.ds.cpuif_data_width

        self.entries: List[Dict[str, Any]] = []
        self.groups: List[Dict[str, Any]] = []
        self.gap_segments: List[Dict[str, Any]] = []

        # Index field widths are derived from the declared dimension sizes, so
        # a dense one-dimensional ``x[64]`` array gets a full 6-bit index
        # instead of being truncated to the width used by a 2x3 fixture.
        self.row_width = 1
        self.col_width = 1
        self.has_two_dimensional_array = False
        self.has_array = False

        self._collect_entries()
        self._compute_index_widths()
        self._build_groups_and_gaps()

    # ------------------------------------------------------------------
    # Collection
    # ------------------------------------------------------------------
    def _collect_entries(self) -> None:
        # ``unroll=True`` yields every concrete array instance with its current
        # indices already resolved, and ``absolute_address`` includes the
        # instance's array offsets.
        for node in self.top_node.registers(unroll=True):
            if node.external:
                # External blocks/regs own their own acknowledgment path and are
                # not internal terminals of this tuple.
                continue

            array_dimensions = tuple(node.array_dimensions or ())
            current_idx = node.current_idx
            indices = tuple(current_idx) if current_idx is not None else ()

            base_address = int(
                node.absolute_address - self.top_node.absolute_address
            )

            regwidth = int(node.get_property("regwidth"))
            accesswidth = int(node.get_property("accesswidth"))
            if regwidth == accesswidth:
                subwords: List[Tuple[Optional[int], int, int]] = [
                    (None, 0, accesswidth // 8)
                ]
            else:
                n_subwords = regwidth // accesswidth
                subword_stride = accesswidth // 8
                subwords = [
                    (idx, idx * subword_stride, subword_stride)
                    for idx in range(n_subwords)
                ]

            array_key = None
            if array_dimensions:
                self.has_array = True
                array_key = (
                    str(node.parent.get_path()),
                    node.inst_name,
                    array_dimensions,
                )

            for subword_index, subword_offset, size_bytes in subwords:
                self.entries.append({
                    "path": node.get_path(),
                    "address": base_address + subword_offset,
                    "size_bytes": size_bytes,
                    "regwidth": regwidth,
                    "accesswidth": accesswidth,
                    "array_dimensions": array_dimensions,
                    "indices": indices,
                    "array_stride": node.array_stride,
                    "array_key": array_key,
                    "subword_index": subword_index,
                    "readable": bool(node.has_sw_readable),
                    "writable": bool(node.has_sw_writable),
                    "is_array_member": bool(array_dimensions),
                })

        self.entries.sort(key=lambda entry: (entry["address"], entry["path"]))

    def _compute_index_widths(self) -> None:
        array_dimensions = [
            entry["array_dimensions"]
            for entry in self.entries
            if entry["array_dimensions"]
        ]
        if not array_dimensions:
            return

        # Dimension zero is always rendered as ``row`` (this also gives the
        # correct full index width for a one-dimensional array).  The second
        # dimension is only meaningful for arrays with at least two dims.
        first_dimension_counts = [dims[0] for dims in array_dimensions]
        self.row_width = max(1, clog2(max(first_dimension_counts)))

        two_dimensional = [dims for dims in array_dimensions if len(dims) >= 2]
        if two_dimensional:
            self.has_two_dimensional_array = True
            second_dimension_counts = [dims[1] for dims in two_dimensional]
            self.col_width = max(1, clog2(max(second_dimension_counts)))

    # ------------------------------------------------------------------
    # Gap classification
    # ------------------------------------------------------------------
    @staticmethod
    def _flat_index(indices: Tuple[int, ...], dimensions: Tuple[int, ...]) -> int:
        """Row-major logical index; the last dimension varies fastest."""
        flat = 0
        multiplier = 1
        for dim_index in range(len(dimensions) - 1, -1, -1):
            flat += indices[dim_index] * multiplier
            multiplier *= dimensions[dim_index]
        return flat

    def _make_gap(
        self,
        low: int,
        high: int,
        gap_class: str,
        previous: Optional[Dict[str, Any]] = None,
        next_group: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        gap: Dict[str, Any] = {
            "low": low,
            "high": high,
            "class": gap_class,
        }
        if previous is not None:
            prev_entry = previous["entries"][0]
            gap["previous_address"] = previous["address"]
            gap["previous_path"] = prev_entry["path"]
            gap["previous_indices"] = list(prev_entry["indices"])
        if next_group is not None:
            next_entry = next_group["entries"][0]
            gap["next_address"] = next_group["address"]
            gap["next_path"] = next_entry["path"]
            gap["next_indices"] = list(next_entry["indices"])
        return gap

    def _classify_inter_terminal_gap(
        self,
        previous: Dict[str, Any],
        next_group: Dict[str, Any],
    ) -> str:
        prev_entry = previous["entries"][0]
        next_entry = next_group["entries"][0]

        same_array = (
            prev_entry["array_key"] is not None
            and prev_entry["array_key"] == next_entry["array_key"]
        )
        if not same_array:
            # Between two distinct declared objects: an array and the later
            # independent register, two arrays, or a register and an array.
            return CLASS_OBJECT_GAP

        dimensions = prev_entry["array_dimensions"]
        prev_indices = prev_entry["indices"]
        next_indices = next_entry["indices"]
        if len(dimensions) < 2 or len(prev_indices) != len(dimensions) or \
                len(next_indices) != len(dimensions):
            return CLASS_ARRAY_GAP

        adjacent = self._flat_index(prev_indices, dimensions) + 1 == \
            self._flat_index(next_indices, dimensions)
        if not adjacent:
            # Stride/placement skips one or more logical members or the
            # instances are not consecutive in the unrolled order.
            return CLASS_OBJECT_GAP

        at_row_end = prev_indices[-1] == dimensions[-1] - 1
        at_next_row_start = next_indices[-1] == 0
        if at_row_end and at_next_row_start and len(dimensions) == 2:
            # The hole between the last column of one row and the first
            # column of the next row is the cross-row unallocated slot.
            return CLASS_ROW_GAP
        return CLASS_ARRAY_GAP

    def _build_groups_and_gaps(self) -> None:
        by_address: "OrderedDict[int, List[Dict[str, Any]]]" = OrderedDict()
        for entry in self.entries:
            by_address.setdefault(entry["address"], []).append(entry)

        for address, entries_at_address in by_address.items():
            group = {
                "address": address,
                "end": address + max(e["size_bytes"] for e in entries_at_address) - 1,
                "entries": entries_at_address,
                "readable": any(e["readable"] for e in entries_at_address),
                "writable": any(e["writable"] for e in entries_at_address),
            }
            self.groups.append(group)

        if not self.groups:
            return

        first = self.groups[0]
        if first["address"] > 0:
            self.gap_segments.append(
                self._make_gap(0, first["address"] - 1, CLASS_OUTSIDE,
                               next_group=first)
            )

        for previous, next_group in zip(self.groups, self.groups[1:]):
            low = previous["end"] + 1
            high = next_group["address"] - 1
            if low > high:
                # Adjacent sub-words of one wide register.
                continue
            gap_class = self._classify_inter_terminal_gap(previous, next_group)
            self.gap_segments.append(
                self._make_gap(low, high, gap_class, previous, next_group)
            )

        last = self.groups[-1]
        maximum_address = (1 << self.addr_width) - 1
        low = last["end"] + 1
        if low <= maximum_address:
            self.gap_segments.append(
                self._make_gap(low, maximum_address, CLASS_OUTSIDE,
                               previous=last)
            )

    # ------------------------------------------------------------------
    # Tooling-facing description
    # ------------------------------------------------------------------
    def summary(self) -> Dict[str, Any]:
        """JSON-friendly description of coordinates, offsets and gaps."""
        return {
            "module_name": self.exp.ds.module_name,
            "address_width": self.addr_width,
            "data_width": self.data_width,
            "row_width": self.row_width,
            "col_width": self.col_width,
            "has_array": self.has_array,
            "has_two_dimensional_array": self.has_two_dimensional_array,
            "entries": self.entries,
            "groups": [
                {
                    "address": group["address"],
                    "end": group["end"],
                    "readable": group["readable"],
                    "writable": group["writable"],
                    "paths": [entry["path"] for entry in group["entries"]],
                }
                for group in self.groups
            ],
            "gap_segments": self.gap_segments,
        }

    # ------------------------------------------------------------------
    # SystemVerilog rendering
    # ------------------------------------------------------------------
    def _literal(self, value: int, width: int) -> str:
        return str(SVInt(value, width))

    def get_implementation(self) -> str:
        """
        Render the synthesis-safe tuple decoder and published-result hold.

        Returns an empty string for designs that contain no internal registers
        (for example an addrmap consisting solely of external blocks).
        """
        if not self.entries:
            return ""

        aw = self.addr_width
        rw = self.row_width
        cw = self.col_width
        dw = self.data_width
        reset_event = self.exp.dereferencer.get_always_ff_event(
            self.exp.cpuif.reset
        )
        reset_signal = self.exp.dereferencer.get_resetsignal(
            self.exp.cpuif.reset
        )

        lines: List[str] = []
        lines.append("// Compact sparse-array terminal tuple.")
        lines.append("// Comparator-only decoder: size follows the number of")
        lines.append("// declared members, not the logical address capacity.")
        for name in _CLASS_ORDER:
            lines.append(f"localparam [2:0] {name} = {_CLASS_SV_VALUE[name]};")
        lines.append("")
        lines.append("typedef struct packed {")
        lines.append("    logic        valid;            // address is a real register/sub-word terminal")
        lines.append("    logic        is_gap;          // address is in an unallocated interval")
        lines.append("    logic [2:0]  cls;             // AT_CLASS_* classification")
        lines.append(f"    logic [{aw-1}:0] offset;      // actual selected relative byte offset")
        lines.append(f"    logic [{rw-1}:0] row;         // real array dimension 0 index")
        lines.append(f"    logic [{cw-1}:0] col;         // real array dimension 1 index")
        lines.append("    logic        sw_readable;     // static SW read qualification")
        lines.append("    logic        sw_writable;     // static SW write qualification")
        lines.append("    logic        access_qualified; // current access passes SW qualification")
        lines.append("} at_terminal_tuple_t;")
        lines.append("")
        lines.append("at_terminal_tuple_t address_terminal;")
        lines.append("at_terminal_tuple_t terminal_published;")
        lines.append("logic terminal_published_valid;")
        lines.append("logic terminal_published_is_wr;")
        lines.append(f"logic [{dw-1}:0] terminal_published_data;")
        lines.append("logic terminal_published_err;")
        lines.append("")
        lines.append("always_comb begin")
        lines.append("    address_terminal = '0;")
        lines.append("    address_terminal.cls = " + CLASS_OUTSIDE + ";")
        lines.append("    address_terminal.offset = cpuif_addr;")

        # One explicit comparator branch per concrete terminal address.
        for group in self.groups:
            representative = group["entries"][0]
            address_literal = self._literal(group["address"], aw)
            class_name = (
                CLASS_ARRAY_MEMBER if representative["is_array_member"]
                else CLASS_STANDALONE
            )
            row_index = representative["indices"][0] if representative["indices"] else 0
            col_index = representative["indices"][1] if len(representative["indices"]) > 1 else 0

            lines.append(f"    if (cpuif_addr == {address_literal}) begin")
            lines.append("        address_terminal.valid = 1'b1;")
            lines.append("        address_terminal.is_gap = 1'b0;")
            lines.append(f"        address_terminal.cls = {class_name};")
            lines.append(f"        address_terminal.row = {self._literal(row_index, rw)};")
            lines.append(f"        address_terminal.col = {self._literal(col_index, cw)};")
            lines.append(
                "        address_terminal.sw_readable = "
                f"1'b{1 if group['readable'] else 0};"
            )
            lines.append(
                "        address_terminal.sw_writable = "
                f"1'b{1 if group['writable'] else 0};"
            )
            lines.append("    end")

        # Gap intervals are only decoded when no real terminal matched.
        lines.append("")
        lines.append("    if (!address_terminal.valid) begin")
        max_address = (1 << aw) - 1
        for gap in self.gap_segments:
            low_literal = self._literal(gap["low"], aw)
            high_literal = self._literal(gap["high"], aw)
            if gap["low"] == 0:
                address_condition = f"(cpuif_addr <= {high_literal})"
            elif gap["high"] == max_address:
                address_condition = f"(cpuif_addr >= {low_literal})"
            else:
                address_condition = (
                    f"(cpuif_addr >= {low_literal}) && "
                    f"(cpuif_addr <= {high_literal})"
                )
            lines.append(
                f"        if ({address_condition}) begin"
            )
            lines.append("            address_terminal.is_gap = 1'b1;")
            # Use the named class localparam so every classification constant
            # is referenced and the generated RTL is self-documenting.
            lines.append(f"            address_terminal.cls = {gap['class']};")
            lines.append("        end")
        lines.append("    end")
        lines.append("")
        lines.append(
            "    address_terminal.access_qualified = "
            "address_terminal.valid & decoded_req & "
            "(decoded_req_is_wr ? address_terminal.sw_writable "
            ": address_terminal.sw_readable);"
        )
        lines.append("end")
        lines.append("")
        lines.append("// Snapshot of the tuple belonging to the most recently")
        lines.append("// accepted bus result.  Presenting a later address only")
        lines.append("// changes address_terminal; the published identity, data")
        lines.append("// and error stay tied to the result that was actually")
        lines.append("// returned until the next transfer is accepted.")
        lines.append(f"always_ff {reset_event} begin")
        lines.append(f"    if ({reset_signal}) begin")
        lines.append("        terminal_published <= '0;")
        lines.append("        terminal_published_valid <= 1'b0;")
        lines.append("        terminal_published_is_wr <= 1'b0;")
        lines.append("        terminal_published_data <= '0;")
        lines.append("        terminal_published_err <= 1'b0;")
        lines.append("    end else if (cpuif_rd_ack || cpuif_wr_ack) begin")
        lines.append("        terminal_published_valid <= 1'b1;")
        lines.append("        terminal_published_is_wr <= decoded_req_is_wr;")
        lines.append("        terminal_published <= address_terminal;")
        lines.append("        terminal_published_err <= cpuif_rd_err | cpuif_wr_err;")
        lines.append("        if (decoded_req_is_wr) begin")
        lines.append("            terminal_published_data <= cpuif_wr_data;")
        lines.append("        end else begin")
        lines.append("            terminal_published_data <= cpuif_rd_data;")
        lines.append("        end")
        lines.append("    end")
        lines.append("end")

        return "\n".join(lines) + "\n"
