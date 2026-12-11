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

If only one region of the address map suffers from a large readback fan-in, the
uniform fanin retiming stage can be too blunt of an instrument: it adds a cycle
of latency to *every* read, including small register groups whose read paths are
already fast. For these designs, a segmented fast/slow read path can be enabled
via the ``read_slow_region`` exporter option. Reads inside the designated
byte-address range are served by a region-local partitioned readback mux with a
retiming cut (one extra cycle), while all other reads keep the original
zero-latency direct response. A small in-order response tracker merges the two
latency classes so that data and error responses always stay bound to the
request that produced them, even for adjacent fast/slow accesses and illegal
addresses. The tracker's depth is a small constant derived from the pipeline
window, and the slow partition geometry is derived from the region's own span,
so neither scales with unused address space.
