Register Block Architecture
===========================

The generated register block RTL is organized into several sections.
Each section is automatically generated based on the source register model and
is rendered into the output register block SystemVerilog RTL.

.. figure:: diagrams/arch.png

Although it is not completely necessary to know the inner workings of the
generated RTL, it can be helpful to understand the implications of various
exporter configuration options.


CPU Interface
-------------
The CPU interface logic layer provides an abstraction between the
application-specific bus protocol and the internal register file logic.
This logic layer normalizes external CPU read & write transactions into a common
:ref:`cpuif_protocol` that is used to interact with the register file.


Address Decode
--------------
A common address decode operation is generated which computes individual access
strobes for each software-accessible register in the design.
This operation is performed completely combinationally.


Sparse Array Terminal Tuple
---------------------------
When a register array is declared with a stride larger than the register width
(for example ``reg my_reg[2][3] @ 0x20 += 32`` for a 32-bit register), the six
concrete members land at byte offsets ``0x20``, ``0x40``, ``0x60``, ``0x80``,
``0xA0`` and ``0xC0``.  The slots between them are unallocated, and an
independent register placed at ``0x100`` follows the array.  An empty slot and
a legal member that happens to reset to zero both read back as zero, so the bus
data alone cannot identify which row/column or whether the address was a gap.

By default the exporter additionally generates a compact terminal description
inside the module:

* ``address_terminal`` is a combinational packed tuple for the address
  currently presented on the bus.  It independently reports:

  * ``valid`` -- the address is a real register/sub-word terminal;
  * ``is_gap`` and ``cls`` -- one of ``AT_CLASS_ARRAY_MEMBER``,
    ``AT_CLASS_STANDALONE`` (a non-array object such as the later independent
    register), ``AT_CLASS_ARRAY_GAP`` (an ordinary inter-column slot),
    ``AT_CLASS_ROW_GAP`` (the unallocated slot at a row boundary),
    ``AT_CLASS_OBJECT_GAP`` (between distinct declared objects) and
    ``AT_CLASS_OUTSIDE`` (outside the implemented map);
  * ``offset`` -- the actual selected relative byte offset;
  * ``row`` and ``col`` -- the array's real zero-based indices, with widths
    derived from the declared dimension sizes (a dense one-dimensional
    ``x[64]`` array gets a full 6-bit index);
  * ``sw_readable`` / ``sw_writable`` -- the static software access
    qualification of the terminal;
  * ``access_qualified`` -- whether the current request direction passes that
    qualification together with a decoded request.

* ``terminal_published`` is a registered snapshot of the tuple, response data
  and error status captured when a bus transfer is accepted
  (``cpuif_rd_ack``/``cpuif_wr_ack``), together with a sticky
  ``terminal_published_valid`` and the published write direction.  Presenting a
  later address only changes the combinational ``address_terminal`` view; the
  published identity stays tied to the result that was actually returned until
  the next transfer is accepted.  This keeps an already published legal result
  or gap error attributable even when a following request with a similar low
  address has already been presented.

The decoder is built from explicit comparator branches over the declared
members and interval bounds.  Its control and state therefore scale with the
number of real members, not with the capacity of the logical address space:
overriding ``address_width`` to enlarge the map by 16x does not create an
address-indexed table, memory or per-address flops.  Narrow byte writes continue
to flow through the existing strobe/byte-enable and field merge logic, so a
byte lane only updates the member range selected by the current decode; equal
read data from a neighbor, another member or a zero-reset member never becomes
a write confirmation.  Throughput and the per-interface handshake are
unchanged because the tuple logic only observes existing request/ack signals
and drives no existing control path.  Unallocated addresses already produce an
explicit error within the two-phase CPU transaction when
``err_if_bad_addr=True``; the tuple adds the gap class alongside that response.

The same description is available to tooling and tests as structured data via
``RegblockExporter.address_terminal`` (an
``peakrdl_regblock.address_terminal.AddressTerminalMap``), including
``entries`` with paths/indices/offsets/qualifications and the derived
``gap_segments``.  Set the exporter keyword ``address_terminal_tuple=False`` to
omit the generated tuple logic and keep the emitted module to the legacy
feature set.


Field Logic
-----------
This layer of the register block implements the storage elements and state-change
logic for every field in the design. Field state is updated based on address
decode strobes from software read/write actions, as well as events from the
hardware interface input struct.
This section also assigns any hardware interface outputs.


Readback
--------
The readback layer aggregates and MUXes all readable registers into a single
read response.

For designs with a large number of software-readable registers, an optional
fanin re-timing stage can be enabled. This stage is automatically inserted at a
balanced point in the read-data reduction so that fanin and logic-levels are
optimally reduced.

.. figure:: diagrams/rt-readback-fanin.png
    :width: 65%
    :align: center

A second optional read response retiming register can be enabled in-line with the
path back to the CPU interface layer. This can be useful if the CPU interface protocol
used has a fully combinational response path, and the design's complexity requires
this path to be retimed further.
