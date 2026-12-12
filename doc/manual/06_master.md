# The register master {#master}

This chapter describes the register master: the part of the core through which software runs I2C
transactions. Read it to write a driver, to drive the bus from a host script, or to choose the
FIFO depths and the interrupt. Each write of the data register sends one element to the PHY
([Architecture](#architecture)), and each read pops one status element.

## At a glance {#master-glance}

| Item | Value |
|-------------------|-------------------------------------------------------------------------------|
| Class | `LiteI2CMaster` (`litei2c/core/master.py`), built by `LiteI2C` with `with_master=True` |
| Registers | `active`, `settings`, `addr`, `rxtx`, `status`; `speed_mode` in the PHY |
| Element | `rxtx` write: data, with the `addr` and `settings` values of that moment |
| Status element | `status` fields and `rxtx` read, which pops it |
| FIFOs | TX and RX, depth 1 by default (`i2c_master_tx_fifo_depth`, `i2c_master_rx_fifo_depth`) |
| Interrupt | Optional, when a status element arrives (`with_irq`) |
| Bus ownership | `active` requests the bus from the crossbar and holds it |
| Status | See [status](#intro-status) |

## Registers {#master-registers}

The master has five registers and the PHY one, plus the three event registers of
[Interrupt](#master-irq). In a LiteX SoC their names carry the name of the
core, then `master_` or `phy_`: `i2c_master_rxtx` for a core named `i2c`. The offsets are in the
[Register reference](#registers).

| Register | Bits | Access | Role |
|-------------------------|-----:|-------------|----------------------------------------------|
| `phy_speed_mode` | 2 | Read-write | Speed: 0 = 100 kHz, 1 = 400 kHz, 2 = 1 MHz, 3 = 100 kHz (reserved) |
| `master_active` | 1 | Read-write | 1 requests the bus and holds it, 0 releases it |
| `master_settings` | 17 | Read-write | Lengths and recover bit of the next elements |
| `master_addr` | 7 | Read-write | 7-bit target address of the next elements |
| `master_rxtx` | 32 | Write, read | Write: push one element. Read: pop one status element |
| `master_status` | 18 | Read-only | FIFO flags and fields of the oldest status element |

The fields of `settings` and `status` are listed below. They map one to one onto the element and
the status element of [Architecture](#arch-element).

| Register | Field | Bits | Meaning |
|-------------|---------------------|------:|-------------------------------------------------|
| `settings` | `len_tx` | 7:0 | Bytes to write in this element (0–255); the data word carries up to 4 bytes, values above 4 keep the legacy 4-byte chunk hand-off |
| | `len_rx` | 15:8 | Bytes to read in this element (0–255); the PHY streams one record per 4-byte word and a terminal remainder record in the same transaction |
| | `recover` | 16 | Run a bus recovery |
| `status` | `tx_ready` | 0 | The TX FIFO accepts an element |
| | `rx_ready` | 1 | A status element waits in the RX FIFO |
| | `nack` | 8 | Transaction failed: NACK or bus error |
| | `bus_error` | 9 | The bus misbehaved |
| | `tx_unfinished` | 16 | A 4-byte TX chunk record was returned, the next TX element is expected |
| | `rx_unfinished` | 17 | Intermediate RX word record; more records of the same accepted transaction follow, the terminal record clears it |

## One transaction step by step {#master-transaction}

A write of `rxtx` builds an element from the written data and the values that `addr` and
`settings` hold at that moment, and pushes it into the TX FIFO. Changing `addr` or `settings` afterwards does not
affect the elements already pushed. Software runs a transaction in the following order:

1. Write `phy_speed_mode`, while `active` is 0, then write 1 to `active`.
2. Write `addr` with the 7-bit address and `settings` with the lengths.
3. Wait for `status.tx_ready`, then write the bytes to send to `rxtx`. Without bytes to send
   (a read or a probe), write any value: the write is what starts the transaction.
4. Wait for `status.rx_ready`. The other fields of `status` now describe the transaction.
5. Read `rxtx`: it returns the bytes read and pops the status element.
6. Repeat from step 2 for the next transaction, or write 0 to `active` to release the bus.

The figure below shows the register read of a target: one byte to set the register pointer, then
two bytes read back.

![Register read with the master. Look at the single rxtx write: one element carries the whole
write-then-read, and the PHY answers with one status element.](master_seq.svg)

The status fields other than `tx_ready` and `rx_ready` show the head of the RX FIFO. They are
valid only while `rx_ready` is 1, and they change when software reads `rxtx`. Read `status` first,
then `rxtx`.

## The FIFO contract {#master-fifo}

Two rules keep software and the PHY in step. First, a write of `rxtx` while `tx_ready` is 0 is
lost without notice: the master pushes into the FIFO without checking that it has room. Poll
`tx_ready` before each write.

Second, every element returns exactly one status element, writes included, and software reads
each one. With the default RX FIFO depth of 1, an unread status element blocks the PHY at the end
of the next transaction. In the middle of a long transfer it blocks with SCL held low.

With `clock_domain` other than `sys`, the crossbar FIFOs add 32 entries in each direction
([Clock domain](#arch-clock-domain)).

With the default depths of 1, software alternates: one `rxtx` write, then one or more status
reads for a long read (one record per 4-byte word plus the terminal record). A short access
is still one write and one status read. A long write over 4 bytes keeps the chunk loop, one
element per chunk ([Long transfers](#master-long)).

Deeper FIFOs let software queue several elements and read the status elements later, which saves
polling round trips over a slow bridge. Software reads every status element all the same, in order.
LiteX-M2SDR, which programs a clock generator from gateware, uses depths of 8.

## Long transfers {#master-long}

A read longer than the 4-byte `rxtx` word is one element carrying the full `len_rx`
(0–255). The PHY runs the whole wire access — an optional write prefix, the repeated START
when the direction changes, and all the read bytes — as one accepted transaction and streams
one status element per completed 4-byte word:

- Each intermediate record contains four received bytes (first byte in the most
  significant lane) and has `rx_unfinished` set.
- The terminal record contains the last 1–4 bytes packed in the low lanes and has
  `rx_unfinished` clear; its `nack`/`bus_error` fields report the real outcome of the
  transaction (the master's own NACK of the final read byte is normal and does not set
  `nack`).

Software drains the records in order: poll `rx_ready`, read `status` (the flags describe the
FIFO head), then read `rxtx` to pop the record, repeating until `rx_unfinished` is clear.
The bare-metal [integration example](#integ-baremetal) does this in `i2c_rx_drain()` and the
simulation helper `master_drain()` in `test/i2c_target.py` drives the same loop.

Flow control is bounded by the configured RX FIFO depth
(`i2c_master_rx_fifo_depth`): if software stops draining and the FIFO fills, the PHY holds
SCL low at the next word boundary (the clock generator is frozen in its low phase, so the
bit timing is preserved) until a record is popped. Records already buffered stay readable;
when draining resumes, the remaining bytes continue in the same order on the same wire
transaction — there is no new START and no new command element. The buffer footprint is the
configured FIFO capacity; it does not grow with the requested length.

A following `rxtx` write is a **new** element and therefore a new wire transaction with its
own START/address. Because the PHY only accepts the next element after the current
transaction reaches its end, a short read queued after a long combined access can never
receive the long access's tail word; equal byte values in the two transactions still have
their own records and wire events. With deeper TX FIFOs several non-conflicting elements can
be queued within the configured capacity.

The legacy chunked write path is unchanged for writes over 4 bytes: the first element
announces `len_tx = 5` (four bytes and more), returns a record with `tx_unfinished` set and
holds SCL low until the next `rxtx` write carries the remaining bytes (see
[Long transfers in chunks](#arch-chunks)). Short reads (1–4 bytes) and pure writes keep
their single-element semantics and completion meaning.

For a 6-byte write, the software loop is still: write `settings` with `len_tx = 5` and the
first 4 bytes to `rxtx`, read the status with `tx_unfinished` set, then write `settings`
with `len_tx = 2` and the last 2 bytes.

## Interrupt {#master-irq}

With `with_irq=True`, the master raises an event when a status element arrives in an empty RX
FIFO. The event uses the three event registers of LiteX: `ev_status`, `ev_pending` and
`ev_enable`, each with one field, `rx_ready`. Write 1 to `ev_enable` to enable it, and 1 to
`ev_pending` to clear it after reading the status element.

The event fires on the rising edge of "RX FIFO not empty". With a deeper RX FIFO, a second status
element that arrives before software empties the FIFO does not fire a new event: the handler
reads status elements while `rx_ready` is 1. The interrupt has its status in the
[status](#intro-status) table.

## Sharing the bus with gateware {#master-sharing}

The master is one port of the crossbar ([Sharing the bus](#arch-crossbar)). While software holds
`active` at 1, gateware users of the same core wait. Software that shares the bus with gateware
writes 1 to `active` only around its transactions, and 0 as soon as they end.

Writing 0 to `active` in the middle of a long transfer leaves the PHY waiting for the next chunk
with SCL low. The bus then stays blocked for every user. Release the bus only after the last
status element.

## In the code {#master-code}

| Item | File and role |
|---------------------|-----------------------------------------------------------------------|
| `LiteI2CMaster` | `litei2c/core/master.py`: registers, TX and RX `SyncFIFO`, event manager |
| `speed_mode` | `litei2c/phy/generic.py`: the PHY register |
| Master port | `litei2c/__init__.py`: the master on the first crossbar port |

Next: [Getting started](#getting-started) runs the master in simulation, step by step.
