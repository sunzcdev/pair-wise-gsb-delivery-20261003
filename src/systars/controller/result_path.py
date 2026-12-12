"""
ResultPath - the L1 -> L2 hop: the fabric's results into the Combiner.

In the KPU's CSP model (kpu-sim, ``docs/01-architecture/kpu-execution-model.md``) the
result path takes the fabric's results from L1 into L2, where the Combiner merges them
(#68). This process holds the tile's L1 result buffers and writes their rows into the
Combiner (``memory/combiner.py``): its write port, shared with the BlockMover's inbound
leg, which writes only in the clocks this process leaves free.

- The **north** result buffers (output-stationary) take the C tile the fabric sends
  north at the end of a reduction; the **south** ones (weight- and input-stationary)
  take the partial sums leaving the bottom row. Each turns its columns back into
  row-major rows (``memory/stream_buffer.py``). A descriptor's side is the fabric
  mode at the clock it was accepted; a later mode change does not move it.
- A **result tile** is described by the Streamer when it starts the COMPUTE that
  produces it (``tile_*``): its Combiner rows (``rd``, ``rows``), merge or overwrite
  (``accumulate``), the epilogue code, and the command's ID and ``cmd_sync``. The
  descriptors wait in one in-order queue per side (the Streamer starts a producing
  command only when its side has room, ``tile_ready``), and the rows that arrive fill
  the oldest descriptor of their own side. Each side keeps its own row progress, so a
  side with no rows yet does not block the other.

**The process:**

- *Inputs:* the result tiles' descriptors, in order per side; the fabric's result rows,
  through the L1 result buffers. Its Combiner slot was taken by the Streamer's
  ``ACQUIRE`` as the COMPUTE started.
- *Fires* on every result row as it leaves an L1 result buffer. With both sides built,
  the buffers hold a row until it wins the shared Combiner write port; the older
  accepted descriptor goes first. A row with no descriptor for its side is an error
  (``RESULT_WITHOUT_COMMAND``) and is dropped so it cannot corrupt a later tile.
- *Outputs:* the rows in the Combiner; once a tile's last row is in, the ``result``
  event (``result_id``, ``result_sync``), on which ``SystolicTop`` emits the Combiner
  slot's tile-ready token (``SIGNAL``) to the BlockMover's outbound leg. A tile of an
  untracked command (``hold``) also completes that command then (``held``).
- *Credits returned:* none (the L1 result buffers have no credits: the schedule keeps
  them from overflowing, and an overflow is an error). In a dual-mode configuration
  the row handshake stops a result buffer's read while the other side owns the write
  port, keeping its data and descriptor together.

``error`` (sticky) and ``error_kind`` (``L1Error``, from the clock ``error`` rises): a
row without a descriptor, two OS results meeting on a north link
(``array_out_collision``), or a result buffer overflowing. A valid schedule never
raises it.
"""

from amaranth import Cat, Module, Mux, Signal, signed
from amaranth.lib.fifo import SyncFIFO
from amaranth.lib.wiring import Component, In, Out

from ..config import Dataflow, SystolicConfig
from ..errors import FirstErrorKind, L1Error
from ..memory.stream_buffer import ResultBuffers
from .sync import Sync


def result_tile_layout(config: SystolicConfig) -> list[tuple[str, object]]:
    """A result tile's descriptor fields, in the order the queue packs them."""
    rows = config.grid_rows * config.tile_rows
    block = min(config.sp_width // config.input_bits, config.sp_width // config.weight_bits)
    return [("rd", 32), ("accumulate", 1), ("rows", range(block + rows + 1)),
            ("hold", 1), ("id", 8), ("sync", Sync.BITS), ("epilogue", 4)]  # fmt: skip


class ResultPath(Component):
    """The result path (see the module docstring).

    Ports:
        tile_valid, tile_ready, tile_<field>: a result tile's descriptor
            (``result_tile_layout``), taken in the clock ``tile_valid`` is high (the
            Streamer raises it only with ``tile_ready``)
        stationary: The fabric's mode (0 = OS: the north buffers; 1 = the south ones)
        array_out_c_*, array_out_c_valid_*, array_out_psum_*, array_out_psum_valid_*,
            array_out_collision: The fabric's result edges (see ``SystolicArray``)
        combiner_write_req, combiner_write_addr, combiner_write_data,
            combiner_accumulate, combiner_write_epilogue: The Combiner's write port
        result, result_id, result_sync: A tile's results are in the Combiner
        held, held_id, held_sync: An untracked command's results are in: it completes
        busy: A tile is queued or a result buffer holds rows
        error, error_kind: Sticky schedule error, and the first one's ``L1Error``
    """

    # Each result buffer and the kind its error reports (an overflow)
    L1_UNITS = (
        ("north", L1Error.NORTH_RESULT_OVERFLOW),
        ("south", L1Error.SOUTH_RESULT_OVERFLOW),
    )

    def __init__(self, config: SystolicConfig):
        self.config = config
        rows = config.grid_rows * config.tile_rows
        cols = config.grid_cols * config.tile_cols
        self.rows, self.cols = rows, cols
        self.block = min(
            config.sp_width // config.input_bits, config.sp_width // config.weight_bits
        )
        self.supports_os = bool(config.dataflow & Dataflow.OUTPUT_STATIONARY)
        self.supports_stationary = bool(
            config.dataflow & (Dataflow.A_STATIONARY | Dataflow.B_STATIONARY)
        )
        self.layout = result_tile_layout(config)
        ports: dict[str, object] = {"tile_valid": In(1), "tile_ready": Out(1)}
        for name, shape in self.layout:
            ports[f"tile_{name}"] = In(shape)
        ports.update(
            {
                "stationary": In(1),
                "combiner_write_req": Out(1),
                "combiner_write_addr": Out(32),
                "combiner_write_data": Out(signed(config.combiner_width)),
                "combiner_write_epilogue": Out(4),
                "combiner_accumulate": Out(1),
                "result": Out(1),
                "result_id": Out(8),
                "result_sync": Out(Sync.BITS),
                "held": Out(1),
                "held_id": Out(8),
                "held_sync": Out(Sync.BITS),
                "busy": Out(1),
                "error": Out(1),
                "error_kind": Out(4),
                "array_out_collision": In(1),
            }
        )
        for j in range(cols):
            ports[f"array_out_c_{j}"] = In(signed(config.acc_bits))
            ports[f"array_out_c_valid_{j}"] = In(1)
            ports[f"array_out_psum_{j}"] = In(signed(config.acc_bits))
            ports[f"array_out_psum_valid_{j}"] = In(1)
        super().__init__(ports)  # type: ignore[arg-type]

        # L1's result buffers, built here so kpu_gen.trace's probes reach them (None: the
        # dataflow lacks the side). With both sides, a row waits for the shared write port.
        C = cols
        flow_control = self.supports_os and self.supports_stationary
        self.north = (
            ResultBuffers(C, C + 1, config.acc_bits, flow_control=flow_control)
            if self.supports_os
            else None
        )
        self.south = (
            ResultBuffers(C, C + 1, config.acc_bits, flow_control=flow_control)
            if self.supports_stationary
            else None
        )

    def elaborate(self, _platform):
        m = Module()
        cfg = self.config
        R, C, KB = self.rows, self.cols, self.block
        north, south = self.north, self.south
        if north is not None:
            m.submodules.north_results = north
        if south is not None:
            m.submodules.south_results = south

        # Result tiles in flight: one in-order queue and row counter per side. A
        # descriptor is pinned to the side active when it is accepted. Deep enough for
        # every tile of a side in flight: a command's last row is written about
        # D + R + C + KB clocks after it starts, and streams start R or more apart.
        width = sum(Signal(shape).shape().width for _, shape in self.layout)
        depth = 2 + -(-(cfg.spad_read_delay + 6 + R + C + KB) // R)
        order_bits = 32  # acceptance time, for the shared write port's arbitration

        def make_channel(name):
            m.submodules[f"{name}_descriptors"] = q = SyncFIFO(
                width=width + order_bits, depth=max(4, depth)
            )
            tile, offset = {}, 0
            for field, shape in self.layout:
                w = Signal(shape).shape().width
                tile[field] = q.r_data[offset : offset + w]
                offset += w
            return {
                "name": name,
                "q": q,
                "tile": tile,
                "order": q.r_data[width : width + order_bits],
                "row_count": Signal(range(KB + R + 1), name=f"{name}_row_count"),
            }

        channels = []
        if north is not None:
            channels.append(make_channel("north"))
        if south is not None:
            channels.append(make_channel("south"))
        north_ch = channels[0] if north is not None else None
        if south is not None:
            south_ch = channels[1] if north is not None else channels[0]
        else:
            south_ch = None

        epoch = Signal(order_bits)
        m.d.sync += epoch.eq(epoch + 1)
        descriptor = Cat(*(getattr(self, f"tile_{name}") for name, _ in self.layout))

        def connect(channel, enable):
            m.d.comb += [
                channel["q"].w_en.eq(self.tile_valid & enable),
                channel["q"].w_data.eq(Cat(descriptor, epoch)),
            ]

        if north_ch is not None and south_ch is not None:
            connect(north_ch, ~self.stationary)
            connect(south_ch, self.stationary)
            m.d.comb += self.tile_ready.eq(
                Mux(self.stationary, south_ch["q"].w_rdy, north_ch["q"].w_rdy)
            )
        else:
            connect(channels[0], 1)
            m.d.comb += self.tile_ready.eq(channels[0]["q"].w_rdy)

        # A side still admits results while its descriptor is in flight, even after a
        # mode switch. The inactive side's stale fabric outputs are ignored when it has
        # no descriptor to receive them.
        if north is not None:
            north_en = north_ch["q"].r_rdy | ~self.stationary if south is not None else 1
            for j in range(C):
                m.d.comb += [
                    getattr(north, f"in_{j}").eq(getattr(self, f"array_out_c_{j}")),
                    getattr(north, f"in_valid_{j}").eq(
                        north_en & getattr(self, f"array_out_c_valid_{j}")
                    ),
                ]
        if south is not None:
            south_en = south_ch["q"].r_rdy | self.stationary if north is not None else 1
            for j in range(C):
                m.d.comb += [
                    getattr(south, f"in_{j}").eq(getattr(self, f"array_out_psum_{j}")),
                    getattr(south, f"in_valid_{j}").eq(
                        south_en & getattr(self, f"array_out_psum_valid_{j}")
                    ),
                ]

        error = Signal()
        local_kind = Signal(4)  # the first of this process's own errors

        def fault(k: L1Error):
            m.d.sync += error.eq(1)
            with m.If(~error):
                m.d.sync += local_kind.eq(k)

        # The rows: each side's L1 result buffer -> its oldest descriptor -> the shared
        # Combiner write port. The older accepted descriptor wins when both have a row.
        def row_of(channel):
            return north if channel is north_ch else south

        def eligible(channel):
            return row_of(channel).out_valid & channel["q"].r_rdy

        write = {}
        if len(channels) == 2:
            north_older = Signal()
            m.d.comb += north_older.eq(
                (epoch - north_ch["order"]) >= (epoch - south_ch["order"])
            )
            write[north_ch["name"]] = Signal()
            write[south_ch["name"]] = Signal()
            m.d.comb += [
                write["north"].eq(eligible(north_ch) & (~eligible(south_ch) | north_older)),
                write["south"].eq(eligible(south_ch) & ~write["north"]),
            ]
        else:
            channel = channels[0]
            write[channel["name"]] = Signal()
            m.d.comb += write[channel["name"]].eq(eligible(channel))

        for channel in channels:
            name, q, rb = channel["name"], channel["q"], row_of(channel)
            tile, row_count = channel["tile"], channel["row_count"]
            with m.If(write[name]):
                m.d.comb += [
                    self.combiner_write_req.eq(1),
                    self.combiner_write_addr.eq(tile["rd"] + row_count),
                    self.combiner_write_data.eq(rb.out_data),
                    self.combiner_accumulate.eq(tile["accumulate"]),
                    self.combiner_write_epilogue.eq(tile["epilogue"]),
                ]
                with m.If(row_count == tile["rows"] - 1):
                    m.d.sync += row_count.eq(0)
                    m.d.comb += [
                        q.r_en.eq(1),
                        self.result.eq(1),
                        self.result_id.eq(tile["id"]),
                        self.result_sync.eq(tile["sync"]),
                        self.held.eq(tile["hold"]),
                        self.held_id.eq(tile["id"]),
                        self.held_sync.eq(tile["sync"]),
                    ]
                with m.Else():
                    m.d.sync += row_count.eq(row_count + 1)

            # A row with no descriptor is consumed and reported. It cannot start the
            # next tile, even when that tile is already queued behind it.
            with m.If(rb.out_valid & ~q.r_rdy):
                fault(L1Error.RESULT_WITHOUT_COMMAND)

            # In a dual configuration, hold the row until it owns the write port.
            if getattr(rb, "flow_control", False):
                m.d.comb += rb.out_ready.eq(write[name] | (rb.out_valid & ~q.r_rdy))

        with m.If(self.array_out_collision):
            fault(L1Error.NORTH_COLLISION)

        # A descriptor is pending from the clock after its acceptance until its last
        # row is written; a result buffer is active while it really holds rows.
        busy = []
        for channel in channels:
            q = channel["q"]
            busy.extend((q.r_rdy, row_of(channel).busy))
        m.d.comb += self.busy.eq(Cat(*busy).any())

        # This process's own errors, then each result buffer's: the first to rise names
        # the kind
        buffers = {"north": north, "south": south}
        units = [(error, local_kind)] + [
            (buffers[name].error, k) for name, k in self.L1_UNITS if buffers[name] is not None
        ]
        m.submodules.first_kind = first = FirstErrorKind(len(units), 4)
        for i, (err, k) in enumerate(units):
            m.d.comb += [getattr(first, f"error_{i}").eq(err), getattr(first, f"kind_{i}").eq(k)]
        m.d.comb += [self.error.eq(first.error), self.error_kind.eq(first.kind)]
        return m
