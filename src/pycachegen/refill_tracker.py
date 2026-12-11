from enum import Enum

from amaranth import Array, Cat, Module, Signal, unsigned
from amaranth.lib import wiring
from amaranth.lib.wiring import In
from amaranth.utils import exact_log2

from .cache_config import InternalCacheConfig
from .interfaces import RefillTrackerSignature


class RefillStates(Enum):
    """Per-set status of a direct-mapped line with respect to its refill/replacement lifecycle.

    The values are deliberately encoded on two bits so the status can be observed directly in simulation and in
    generated waveforms.
    """

    # no valid line resides in the set yet (or the set was flushed)
    INVALID = 0
    # the backend is currently filling the line; a stale tag from a recycled line must not be served as a hit
    FILLING = 1
    # while the backend was filling, another address with the same lower bits arrived and requested the set
    CONFLICT = 2
    # the replacement has completed and the stored final tag really identifies readable data
    VALID = 3


class RefillTracker(wiring.Component):
    def __init__(self, config: InternalCacheConfig) -> None:
        """Tracks the refill/replacement status of every set.

        The tracker provides a *verifiable hit qualification*: a tag match only counts as a hit once the line of the
        queried set is in :attr:`RefillStates.VALID` and the stored final tag matches. While a replacement is active
        (:attr:`RefillStates.FILLING` or :attr:`RefillStates.CONFLICT`), a recycled old tag can thus never briefly
        impersonate a hit.

        Every set keeps its own independent state, so sets that are not involved in an active refill can still answer
        qualified hits in parallel. The extra storage only grows with the number of sets (active sets) and the tag
        width of the in-flight refills.

        A backend response is only accepted if it targets the set that is actually being refilled and carries the tag
        of the (possibly updated) in-flight refill. Responses with a wrong selection (wrong set) or late, invalid
        responses (an old tag whose refill has already been superseded) are ignored and never alter the qualification
        of the following legitimate data.

        Args:
            config (InternalCacheConfig): The cache configuration.
        """
        self.config = config
        self.num_sets = config.num_sets
        self.tag_width = config.tag_width
        self.beats_per_block = config.read_block_requests_needed
        super().__init__({"port": In(RefillTrackerSignature(config))})

    def elaborate(self, platform):
        m = Module()

        num_sets = self.num_sets
        port = self.port

        # Per-set storage. The state is two bits wide to hold any RefillStates value.
        state_regs = Array([Signal(2, name=f"refill_state_{i}") for i in range(num_sets)])
        # Authoritative tag of the (in-flight or completed) refill for every set.
        tag_regs = Array([Signal(unsigned(self.tag_width), name=f"refill_tag_{i}") for i in range(num_sets)])
        # Number of refill beats already accepted for the active refill of every set.
        beat_width = exact_log2(self.beats_per_block) + 1
        beat_regs = Array([Signal(unsigned(beat_width), name=f"refill_beats_{i}") for i in range(num_sets)])

        # Combinational view of the queried set.
        queried_state = Signal(2)
        queried_tag = Signal(unsigned(self.tag_width))
        queried_in_flight = Signal()
        m.d.comb += [
            queried_state.eq(state_regs[port.index]),
            queried_tag.eq(tag_regs[port.index]),
            queried_in_flight.eq(
                (queried_state == RefillStates.FILLING.value) | (queried_state == RefillStates.CONFLICT.value)
            ),
        ]

        # A response belongs to the active refill only if the selection (set) and the in-flight tag both match.
        response_state = Signal(2)
        response_matches = Signal()
        m.d.comb += [
            response_state.eq(state_regs[port.response_index]),
            response_matches.eq(
                port.response_valid
                & (
                    (response_state == RefillStates.FILLING.value)
                    | (response_state == RefillStates.CONFLICT.value)
                )
                & (tag_regs[port.response_index] == port.response_tag)
            ),
        ]

        # A set is busy exactly while it is in FILLING(1) or CONFLICT(2). With the chosen encoding these are precisely
        # the states whose two bits differ (INVALID=00 and VALID=11 have equal bits), so an XOR gives the busy flag.
        busy_per_set = [state_regs[i][0] ^ state_regs[i][1] for i in range(num_sets)]

        # Combinational outputs.
        m.d.comb += [
            port.state.eq(queried_state),
            port.final_tag.eq(queried_tag),
            # A qualified hit requires a completed replacement (VALID) and an actual tag match. During FILLING or
            # CONFLICT the recycled old tag is explicitly disqualified even if it happens to compare equal.
            port.qualified_hit.eq((queried_state == RefillStates.VALID.value) & (queried_tag == port.tag)),
            port.in_flight.eq(queried_in_flight),
            port.busy.eq(Cat(busy_per_set).any()),
        ]

        # A flush has the highest priority and returns every set to INVALID.
        with m.If(port.flush):
            for i in range(num_sets):
                m.d.sync += [
                    state_regs[i].eq(RefillStates.INVALID.value),
                    beat_regs[i].eq(0),
                ]
        with m.Else():
            # Start a replacement/refill for a set. Restarting an already active set supersedes the old refill: the
            # final tag is updated and the beat counter restarted while the set stays in a non-serving state.
            with m.If(port.start_refill):
                m.d.sync += [
                    state_regs[port.index].eq(RefillStates.FILLING.value),
                    tag_regs[port.index].eq(port.tag),
                    beat_regs[port.index].eq(0),
                ]

            # Another address with the same lower bits arrives while this set is busy. Move into the independent
            # CONFLICT state and adopt the new tag so that late responses for the recycled address are rejected.
            with m.Elif(port.conflict_request):
                with m.If(
                    (state_regs[port.index] == RefillStates.FILLING.value)
                    | (state_regs[port.index] == RefillStates.CONFLICT.value)
                ):
                    m.d.sync += [
                        state_regs[port.index].eq(RefillStates.CONFLICT.value),
                        tag_regs[port.index].eq(port.tag),
                        beat_regs[port.index].eq(0),
                    ]

            # Accept matching refill beats independently for every set. Wrong-selection or stale-tag responses simply
            # fall through and change nothing, so the qualification of the following legitimate data stays intact.
            with m.If(response_matches):
                with m.If(
                    port.response_last & (beat_regs[port.response_index] == self.beats_per_block - 1)
                ):
                    # Replacement finished: the line now really holds readable data for its final tag.
                    m.d.sync += [
                        state_regs[port.response_index].eq(RefillStates.VALID.value),
                        beat_regs[port.response_index].eq(0),
                    ]
                with m.Else():
                    m.d.sync += beat_regs[port.response_index].eq(beat_regs[port.response_index] + 1)

        return m
