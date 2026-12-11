Known Limitations
=================

Not all SystemRDL features are supported by this exporter. For a listing of
supported properties, see the appropriate property listing page in the sections
that follow.


Alias Registers
---------------
Registers instantiated using the ``alias`` keyword are not supported yet.


Unaligned Registers
-------------------
All address offsets & strides shall be a multiple of the cpuif bus width used. Specifically:

* Bus width is inferred by the maximum accesswidth used in the regblock.
* Each component's address and array stride shall be aligned to the bus width.


Uniform accesswidth
-------------------
All registers within a register block shall use the same accesswidth.

One exception is that registers with regwidth that is narrower than the cpuif
bus width are permitted, provided that their regwidth is equal to their accesswidth.

For example:

.. code-block:: systemrdl

    // (Largest accesswidth used is 32, therefore the CPUIF bus width is 32)

    reg {
        regwidth = 32;
        accesswidth = 32;
    } reg_a @ 0x00; // OK. Regular 32-bit register

    reg {
        regwidth = 64;
        accesswidth = 32;
    } reg_b @ 0x08; // OK. "Wide" register of 64-bits, but is accessed using 32-bit subwords

    reg {
        regwidth = 8;
        accesswidth = 8;
    } reg_c @ 0x10; // OK. Is aligned to the cpuif bus width

    reg {
        regwidth = 32;
        accesswidth = 8;
    } bad_reg @ 0x14; // NOT OK. accesswidth conflicts with cpuif width


Wide Registers & Fields Spanning Sub-words
------------------------------------------
A "wide" register has ``accesswidth < regwidth`` and is accessed as a series of
software-accessible sub-words. The address of each sub-word is the register's
base address plus the sub-word's byte offset; they are decoded independently
and in the normal low-to-high byte order.

A field is permitted to span multiple sub-words. Two cases are distinguished:

*   **Software-writable, non-buffered.** Each sub-word write is applied only to
    the slice of the field carried by that sub-word. The other slices, any
    unwritten sub-words, and any immediately adjacent register retain their
    prior (legal) content. This makes partial, sub-word-at-a-time updates safe.
    If entire-word atomicity is required, enable write double-buffering (see
    :doc:`udps/write_buffering`), which holds the individual sub-word writes
    until the group completes.

*   **Modified on-read.** A field that uses ``onread`` actions and spans
    multiple sub-words requires read double-buffering, otherwise a multi-
    sub-word read cannot observe a consistent value. This is still reported as
    an error.
