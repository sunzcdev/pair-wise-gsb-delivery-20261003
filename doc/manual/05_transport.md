# Transport layer and test patterns {#transport}

This chapter describes the transport layer, the part of the core that maps converter samples
onto lane octets and back, and the test pattern blocks attached to it. Read it to size the
converter interface of a core and to check a link with a test pattern. The mapping rules of the
standard are explained in [JESD204 in a nutshell](#jesd204-primer).

## At a glance {#tr-glance}

| Item | Value |
|-----------------------|----------------------------------------------------------------|
| Classes | `LiteJESD204BTransportTX`, `LiteJESD204BTransportRX` |
| Group assembler | `LiteJESD204BSampleGroupAssembler` (optional, RX) |
| Test pattern classes | `LiteJESD204BSTPLGenerator`, `LiteJESD204BSTPLChecker` |
| Standards | JESD204B and JESD204C: the same classes |
| User side | One field per converter, `converter0` to `converter<M-1>` |
| Lane side | One field per lane, `lane0` to `lane<L-1>` |
| Lane width | 32 bits (JESD204B), 64 bits (JESD204C) |
| Logic | Combinational mapping (the group assembler is sequential) |
| Clock domain | `jesd` |
| Not supported | Control bits (CS), CF, HD |

## Converter and lane records {#tr-records}

The user side of a core is a record with one field per converter. Each field carries the samples
of that converter for one link clock, packed side by side: sample 0 in the low N bits, the next
sample above it.

The width of a field is `converter_data_width`, a parameter of the core; the number of samples
per link clock is that width divided by N.

The lane side has one field per lane, whose width follows from the converter side: samples per
clock x N' x M / L. The link layer takes 32-bit lanes in JESD204B and 64-bit lanes in JESD204C,
so `converter_data_width` must give exactly that width.

| Link | Lane width | `converter_data_width` |
|----------|------------|--------------------------------|
| JESD204B | 32 bits | 32 x L x N / (M x N') |
| JESD204C | 64 bits | 64 x L x N / (M x N') |

The transport layers assert that `converter_data_width` is a non-zero multiple of N, and the four
cores assert the lane width. The message of a failed lane assertion gives the lane width the
value builds and the `converter_data_width` that fits, with L, M, N and N'.

## Mapping {#tr-mapping}

The transport layer builds each frame in the order of the standard. It takes the S samples of
converter 0, then those of converter 1, up to converter M-1. Each sample is cut into nibbles,
most significant first, and pairs of nibbles make octets.

Lane 0 receives the first F octets of the frame, lane 1 the next F, and so on up to lane L-1.
The figure below shows one link clock of a link with L = 2, M = 4, N = N' = 16 and S = 1, so
F = 4. Each converter gives one 16-bit sample per clock (`converter_data_width` = 16) and each
lane carries one frame of 4 octets.

![Transport mapping for L = 2, M = 4, N' = 16, S = 1. Follow converter 0: its sample splits into
a high and a low octet, which fill the first two octets of lane 0; converter 1 fills the next
two, and converters 2 and 3 fill lane 1.](tr_mapping.svg)

Octet 0 of a lane word, in bits 7 to 0, is the first octet on the line. The sample of converter
0 therefore goes out high octet first, as the standard requires.

When the lane word holds several frames, the transport layer repeats the mapping for each frame,
the first frame in the low octets. With L = 4, M = 4, N' = 16, S = 1 and F = 2, each converter
gives two samples per clock (`converter_data_width` = 32): lane 0 carries sample 0 of converter 0
in octets 0 and 1, then sample 1 in octets 2 and 3.

The RX transport layer applies the same mapping in reverse. Both directions are combinational
and add no latency.

## Staggered converters {#tr-groups}

The combinational RX mapping shows the words of the lane beats it last received. When the
converters of one sample group do not arrive on the same beat, that readback can show a mixed-age
combination that looks complete: the new round of converter 0 next to the previous round of
converter 1. The two words happen to equal an earlier group often enough that a data change alone
cannot tell a late converter from a repeated value.

`LiteJESD204BTransportRX` can add a bounded assembler for this case, enabled with `group_window`.
It carries, per converter, the sample identity (round index) supplied on `sink.valid` and
`sink.round`, and it publishes a group only when every converter of one round has arrived. The
readback of the plain transport layer is unchanged, so a design that does not set `group_window`
sees the same combinational waveform as before.

The assembler has two bounded stages. A reorder window of `group_window` rounds collects the
converters of a round by round index, so a slot never mixes two rounds even when their words are
equal. An output queue of `group_queue_depth` groups holds the rounds whose converters have all
arrived; its head is on `group.source` and stays valid, with stable words, until the downstream
takes it.

| Port | Role |
|---------------------------------|---------------------------------------------------------------|
| `group.sink.valid` (in) | Converter presents a sample on this beat |
| `group.sink.round` (in) | Sampling position (round index) of the sample |
| `group.sink.ready` (in) | Downstream ready for the head group |
| `group.source.valid` (out) | A complete common-round group is presented |
| `group.source.round` (out) | Round of the presented group |
| `group.source.data` (out) | One word per converter of the presented group |
| `group.observed` (out) | Converter produced a sample (a zero word counts) |

An early converter waits for the others for up to `group_timeout` beats (default `group_window`).
A late converter with the same round completes the group on its capture edge, so a completed group
adds at most one pipeline beat. A healthy lockstep beat yields one group per channel beat. A round
that stays incomplete for the timeout is dropped alone, so the following rounds keep their round
order, and a sample of an already-retired round, or one farther ahead than the window, never
patches a newer group. With the downstream stalled, the head group and its words stay valid and
newer legal samples keep filling the window; a full window counts further samples as capacity
rejections rather than overwriting a confirmed result.

The counters `groups_published`, `groups_delivered`, `samples_accepted`, `timeouts`,
`boundary_rejects`, `cross_rounds` and `capacity_rejects` count real events and never change on a
read. `clear` returns every register, flag and counter to its reset value. The state grows with
the configured window, queue depth and number of converters, not with traffic or read cycles.

## Control bits and tail bits {#tr-tail-bits}

The transport layer carries samples only. It inserts no control bits, so CS must be 0, and the
CF and HD modes of the standard are not implemented.

When N is smaller than N', the N bits of the sample sit at the top of the N'-bit word and the
N' - N bits below are tail bits, as in the standard. The TX side sends the tail bits as zeros; the
RX side drops them, whatever their value.

With N = 14 and N' = 16, for example, a sample occupies bits 15 to 2 of its word and bits 1 and 0
are tail bits. On the user side, the sample stays an N-bit value in the converter field
([Converter and lane records](#tr-records)).

A design written for an earlier version of the core, which placed the sample in the low N bits of
the word, may shift the samples in its own logic when N is smaller than N'. Remove that shift.

## Test patterns {#tr-stpl}

The test pattern blocks check the transport mapping and the lanes end to end, without real
samples. The generator produces the transport layer test pattern of the core (STPL, "Simple
Transport Layer Pattern" in the code).

The pattern is a fixed value for each sample position of a frame, the same in every frame. The
checker compares what it receives with the same values.

The figure below shows where the blocks sit. In the TX core, `stpl_enable` replaces the user
samples with the generator output. In the RX core, it sends the transport output to the checker
instead of the user side, which then reads zeros.

![Test pattern path. Follow the cyan path: with stpl_enable set, the generator replaces the user
samples at the TX transport input, and the checker takes the RX transport output and counts the
clocks with a mismatch.](tr_stpl.svg)

The value of sample position *j* of converter *i* comes from a seed, the converter index in the
high octet and the sample index in the low octet. With `stpl_random` set (the default), the seed
goes through a multiplication that spreads the bits over 16 bits; otherwise the seed is the
value.

The generator and the checker both cut the value to N bits, so the pattern works for any N with
`stpl_random` set or cleared. Both ends must use the same setting.

```python
def seed_to_data(seed, random=True):
    return ((seed + 1)*0x31415979 + 1) & 0xffff if random else seed
```

The checker increments its 32-bit `errors` counter by one for each link clock in which at least
one sample differs, while its `enable` input is set; its `clear` input sets the counter to 0. The
RX core drives `enable` with `stpl_enable` and `ready`, so the counter only counts while the
pattern is selected and the lanes carry data, and drives `clear` on the rising edge of
`stpl_enable`: each test starts from 0.

To test a link, enable the pattern at both ends, wait for the link to be ready, then read
`stpl_errors`: a link without error reads 0.

The pattern is the formula above, so the checker passes against a TX core of this project or
against a source programmed with the same sample values. The generator has an `errors` signal
that nothing drives.

## In the code {#tr-code}

| Class | Role |
|---------------------------------------------|------------------------------------------|
| `LiteJESD204BTransportTX` | `litejesd204/transport.py`: samples to lane octets |
| `LiteJESD204BTransportRX` | `litejesd204/transport.py`: lane octets to samples; optional assembler |
| `LiteJESD204BSampleGroupAssembler` | `litejesd204/transport.py`: staggered-converter assembly |
| `LiteJESD204BSTPLGenerator` | `litejesd204/transport.py`: test pattern generator |
| `LiteJESD204BSTPLChecker` | `litejesd204/transport.py`: test pattern checker, `errors` |

The tests `test/test_transport.py`, `test/test_sample_group.py` and `test/test_model.py` check
the mapping and the group assembler against a Python model of the standard
([Simulation and tests](#simulation)).

Where to go next: [JESD204B link layer](#link-204b) for what happens to the lane words,
[TX and RX cores](#cores) for `stpl_enable` and the `stpl_errors` register.
