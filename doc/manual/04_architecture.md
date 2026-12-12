```{=latex}
\part{The core}
```

```{=html}
<h1 class="part">Part II. The core</h1>
```

# Architecture {#architecture}

This chapter describes how LiteI2C is built: its blocks, the stream elements that travel between
them and how several users share one bus. Read it before the PHY and master chapters, or before
you connect your own gateware to the core. The I2C bus itself is explained in
[I2C in a nutshell](#i2c-primer).

## At a glance {#arch-glance}

| Item | Value |
|-------------------|----------------------------------------------------------------------------|
| Top-level class | `LiteI2C` (`litei2c/__init__.py`) |
| Parts | PHY, crossbar, optional register master |
| Role on the bus | Controller only, 7-bit addresses, one controller per bus |
| Unit of work | One element describes a whole access (prefix write, optional repeated-start read); long reads stream several status records, long writes use 4-byte chunk elements |
| Answer | One status record per 4-byte read word plus a terminal record; one status per write/chunk element, with error flags |
| Speeds | 100 kHz, 400 kHz, 1 MHz, chosen by a register |
| Clock | Registers in `sys`; PHY in `clock_domain` (`sys` by default), SCL divisors from `sys_clk_freq` |
| Software access | Master registers (`with_master=True`, default) |
| Gateware access | Crossbar ports (`add_i2c_device`) |
| Status | See [status](#intro-status) |

The constructor takes the parameters below. The master FIFO depths and the interrupt are
described in [The register master](#master).

| Parameter | Role, default |
|----------------------------------------|-----------------------------------------------------|
| `sys_clk_freq` | Frequency in Hz of the PHY clock (`sys`, or `clock_domain`), used for the SCL divisors |
| `pads` | I2C pads; required when `phy` is not given (default `None`) |
| `phy` | An existing PHY; `None` builds `LiteI2CPHYCore` (default `None`) |
| `clock_domain` | Clock domain of the PHY (default `"sys"`, see [Clock domain](#arch-clock-domain)) |
| `with_master` | Adds the register master (default `True`) |
| `i2c_master_tx_fifo_depth` | Elements the master can queue (default `1`) |
| `i2c_master_rx_fifo_depth` | Status elements the master can hold (default `1`) |
| `with_irq` | Adds an interrupt on a returned status element (default `False`) |

## Blocks {#arch-blocks}

LiteI2C has three blocks in a row, as the figure below shows. The register master turns register
writes from the CPU into elements. The crossbar gives the PHY to one user at a time: the master or
a gateware user. The PHY runs the transaction on SCL and SDA and answers with a status element.

![LiteI2C blocks. Follow the cyan path between the crossbar and the PHY: every user, software
through the master registers or gateware through its own port, reaches the bus through the same
element and status element streams.](arch_blocks.svg)

The PHY holds all the I2C knowledge: clock generation, START, STOP, ACK, clock stretching and
error detection ([The PHY](#phy)). The master and the crossbar only move elements and status
elements. A gateware user therefore drives the bus with the same elements as software, without
the CPU.

## Elements and status elements {#arch-element}

The whole core rests on one pair of streams. The user sends an *element* that describes what to
do; the PHY does it and sends back one *status element*. The figure below shows the fields of both.

![The element and the status element. Look at the data field: 32 bits, up to 4 bytes in each
direction; the two length fields that follow describe a whole transaction, write then read, in one
element.](arch_element.svg)

| Field | Bits | Meaning |
|-------------------|-----:|---------------------------------------------------------------|
| `data` | 32 | Bytes to write, in the low `len_tx` bytes (up to 4 per element) |
| `addr` | 7 | 7-bit target address, without the R/W bit |
| `len_tx` | 8 | Bytes to write in this element (0–255); 5 or more with 4 data bytes requests the legacy TX chunk hand-off |
| `len_rx` | 8 | Bytes to read in this element (0–255); the PHY streams one record per 4-byte word and a terminal remainder record in the same transaction |
| `recover` | 1 | Run a bus recovery instead of a transaction |

The status element answers with the fields below.

| Field | Bits | Meaning |
|-------------------|-----:|---------------------------------------------------------------|
| `data` | 32 | Received word: up to 4 bytes, first received in the highest lane; the terminal record packs a short remainder in the low lanes; not meaningful after a write |
| `nack` | 1 | The transaction failed: a NACK of the address or a transmitted byte (the master's normal NACK of the final read byte is not an error) |
| `bus_error` | 1 | The bus misbehaved: not free, stretch timeout, arbitration lost |
| `unfinished_tx` | 1 | A 4-byte TX chunk record: the PHY waits for the next TX element |
| `unfinished_rx` | 1 | An intermediate RX word record: more records of the same transaction follow; the terminal record clears it |

The two lengths decide the shape of the transaction. The table below lists the four shapes; the
PHY chooses the R/W bit of the address byte from them.

| `len_tx` | `len_rx` | Bus sequence |
|---------:|---------:|---------------------------------------------------------------------|
| 0 | 0 | START, address + W, STOP: an address probe |
| > 0 | 0 | START, address + W, bytes, STOP: a write |
| 0 | > 0 | START, address + R, bytes, NACK on the last one, STOP: a read |
| > 0 | > 0 | Write, repeated START, address + R, read, STOP: a write-then-read |

The write-then-read is the usual way to read a register of a sensor or an EEPROM. The written
bytes set the register pointer, and the read returns the content without releasing the bus in
between ([I2C in a nutshell](#i2c-primer)).

## Byte order {#arch-byte-order}

Bytes travel most significant first in both directions. A write of `len_tx` bytes sends the low
`len_tx` bytes of `data`, the highest of them first: `len_tx = 2` with `data = 0x1122` sends
`0x11`, then `0x22`.

A read returns the bytes in the low bytes of `data`, the first byte received in the highest of
them: three bytes `0xa1`, `0xb2`, `0xc3` come back as `0x00a1b2c3`. A one-byte register pointer
followed by one value byte is therefore written as `(reg << 8) | value`.

## Long transfers: streamed reads and chunked writes {#arch-chunks}

An element carries at most 4 data bytes in its 32-bit `data` word, while the length fields
count the whole access (up to 255). The two directions use different long-transfer mechanisms.

**Long reads stream records inside one transaction.** A read of `len_rx` bytes is one element;
the PHY clocks all bytes of the read (ACKing every byte but the last, which it NACKs) and emits
one status record per completed 4-byte word. Each intermediate record has `unfinished_rx` set;
the terminal record carries the remaining 1–4 bytes in the low lanes and clears the flag. The
records cross the RX FIFO (and, in another clock domain, the crossbar CDC FIFO) in order. If the
RX stream cannot accept a record because software has not drained the configured FIFO, the PHY
holds SCL low at the word boundary and freezes the clock phase until room appears; buffered
records stay readable. No new element, START or repeated START is involved between records, so
every record belongs to the one accepted target access and a later short read can never inherit
the previous access's tail.

**Long writes still use chunk elements.** A write longer than 4 bytes is split into elements:
the first announces `len_tx = 5` (four bytes now and more to come); the PHY moves 4 bytes,
returns a status record with `unfinished_tx` set and holds SCL low until the next element
arrives with the remaining bytes. The figure below shows a 6-byte write in two chunks.

![A 6-byte write in two chunks. Look at the grey cell: between the two elements the PHY keeps
SCL low, so the transaction continues with 0xdd without a new START. Software writes settings and
rxtx for each chunk; "pop" means reading status, then rxtx, after each status
element.](arch_chunks.svg)

Each TX chunk counts its bytes again from 0: the second element of the figure has `len_tx = 2`.
The last element of a long write may also carry a full `len_rx`, which turns the transaction into
a write-then-read whose read side streams the records described above.

For a write-then-read with a prefix of at most four bytes (the usual two-byte register pointer),
a single element carries both `len_tx` and the full `len_rx`: the PHY sends the prefix, issues
the repeated START, and streams the whole long read. The simulation suite
(`test/test_multibyte_combined.py`) checks the exact wire events, record ordering and
attribution for lengths below four, at four, and at multiples of four, together with pauses,
clock stretching, NACKed prefixes and FIFO depths.

## Sharing the bus {#arch-crossbar}

The crossbar connects several users to the one PHY. Each user gets a *port*: an element stream
towards the PHY, a status element stream back and an `active` signal. A user raises `active` to
request the bus and keeps it high for as long as it needs the bus.

A round-robin arbiter grants the bus to one requesting user and keeps the grant while that user
holds `active`. The granted user's `active` becomes the `active` input of the PHY, which starts a
transaction only while it is high. The other users wait, their elements held in their streams.

The register master is the first port when `with_master` is `True`. Its `active` register is the
request of software. Software that leaves it at 1 keeps the bus, and no gateware user is served
until it writes 0.

Gateware users get their port with `add_i2c_device()`. It takes an object with the interface of
`LiteI2CCore`: an element `source`, a status element `sink` and an `active` signal.
[Integration](#integration) gives a complete example; the [status](#intro-status) table gives the
status of buses shared by several ports.

## Clock domain {#arch-clock-domain}

The PHY runs in the clock domain named by `clock_domain`, `sys` by default. The registers stay
in `sys`: the crossbar crosses the elements and status elements with two asynchronous FIFOs of 32
entries, and the speed register and the `active` signal are resynchronised into the PHY domain.

`sys_clk_freq` is then the frequency of that domain, since it sets the SCL divisors.

With another domain, give its frequency to `add_i2c_master` with `clk_freq` (LiteX #2797; the
method refuses a `clock_domain` other than `sys` without it), or build `LiteI2C` directly with that
frequency. The FIFOs of the crossbar also queue up to 32 elements, so the
FIFO contract of [The register master](#master-fifo) no longer blocks the PHY after one unread
status element. The option is tested in simulation only ([status](#intro-status)).

## In the code {#arch-code}

| Class | File and role |
|----------------------|---------------------------------------------------------------------|
| `LiteI2C` | `litei2c/__init__.py`: PHY, crossbar, master, `add_i2c_device` |
| `LiteI2CCore` | `litei2c/__init__.py`: interface of a gateware user |
| `LiteI2CCrossbar` | `litei2c/crossbar.py`: ports, round-robin arbiter, optional CDC |
| `LiteI2CMaster` | `litei2c/core/master.py`: registers and FIFOs |
| `LiteI2CPHYCore` | `litei2c/phy/generic.py`: bus sequences and errors |
| `LiteI2CClkGen` | `litei2c/clkgen.py`: SCL generation and clock stretching |
| Stream layouts | `litei2c/common.py`: `i2c_core2phy_layout`, `i2c_phy2core_layout` |

Next: [The PHY](#phy) for the bus sequences, [The register master](#master) for software.
