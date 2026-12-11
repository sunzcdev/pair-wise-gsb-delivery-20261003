from amaranth import Array, Module, Mux, Signal, unsigned
from amaranth.lib import wiring
from amaranth.lib.wiring import In
from amaranth.utils import exact_log2

from .cache_config import InternalCacheConfig, ReplacementPolicies
from .interfaces import BlockStatus, ReplacementPolicySignature


class ReplacementPolicy(wiring.Component):
    def __init__(self, config: InternalCacheConfig) -> None:
        """A module for handling the state of different replacement policies.

        Besides the policy age/tree state, the module keeps one occupancy status per
        (set, way). The status is sized by the cache configuration and tells apart a
        block that is really present (OCCUPIED), a block that is free (EMPTY) and a
        block that was reserved for an in-flight fill (RESERVED). Only real accesses
        that go through the data path update the policy state, so merely querying a
        candidate never changes the following candidates.

        Args:
            config (InternalCacheConfig): The cache configuration.
        """
        self.config = config
        self.num_ways = config.num_ways
        self.num_sets = config.num_sets
        self.policy = config.replacement_policy

        self.num_ways_width = exact_log2(self.num_ways)

        super().__init__({"port": In(ReplacementPolicySignature(config))})

    def elaborate(self, platform) -> Module:
        m = Module()

        # Raw candidate of the configured replacement policy. The effective
        # selection prefers a free block over this candidate when the candidate
        # itself is already occupied.
        policy_candidate = Signal(range(self.num_ways))

        # Occupancy state per set. Two bits per way so that empty, reserved and
        # occupied blocks can be told apart.
        status_bits = Array(
            [
                Signal(unsigned(2 * self.num_ways), init=0, name=f"status_bits_{i}")
                for i in range(self.num_sets)
            ]
        )

        def status_of(way):
            """Status of the given way in the currently selected set."""
            return status_bits[self.port.set].word_select(way, 2)

        if self.policy == ReplacementPolicies.FIFO:
            # Array of the way indices that were accessed last for each set
            next_replacement_regs = Array(
                [Signal(range(self.num_ways), name=f"next_replacement_{i}") for i in range(self.num_sets)]
            )
            # Update the policy state if a block gets replaced
            with m.If(self.port.replace):
                m.d.sync += next_replacement_regs[self.port.set].eq(next_replacement_regs[self.port.set] + 1)

            m.d.comb += policy_candidate.eq(next_replacement_regs[self.port.set])
        elif self.policy == ReplacementPolicies.PLRU_TREE:
            # Array of the tree bits. Store one tree per set.
            # Imagine that the leaves of a tree are the blocks, so there are num_ways leaves per tree.
            # We only need to store one bit for each node above the leaves (so num_ways-1 bits) since
            # the blocks themselves are not of interest.
            # a 1 means that the newest block is within the left subtree ("first" child),
            # a 0 means that it is within the right subtree ("second" child)
            # This does two noteworthy things:
            # 1) When collecting the bits on the path from the root to the newest leaf, they are the inverse
            #    of the index of that block ("the way of the block"). This is useful for when a block gets accessed
            #    since the inverse of the way_i input is already the bits that we need to place on the path
            # 2) The bits on the path to the oldest block are that block's index. This means that when walking down
            #    to the oldest block, at each layer we can compute the position we're currently at by looking at the
            #    bits we've already visited.
            plru_bits = Array(
                [Signal(unsigned(self.num_ways - 1), name=f"plru_bits_{i}") for i in range(self.num_sets)]
            )

            # For each access, update the tree bits
            with m.If(self.port.access):
                # Walk from the leaf up to the root node
                # for each layer, compute the index of the bit in the tree
                for i in range(1, self.num_ways_width + 1):
                    # this is the index of the bit to modify within the layer of the bit itself
                    # i starts at 1 and it will give us the index within the last layer of the tree
                    index_within_layer = self.port.way >> i
                    # now find out the index of the first bit of the current layer with respect to the whole tree
                    # this is just the number of nodes above the current layer
                    index_of_first_bit = (self.num_ways >> i) - 1
                    # so if we add those two together, we get the index of the bit we want to modify
                    total_bit_index = index_within_layer + index_of_first_bit

                    # When we access a block, we want to update all the bits along the path
                    # so that that specific block becomes the newest one
                    # to do so, we just have to enter the negated i-th bit (index i-1) of the accessed way/block
                    new_bit = ~self.port.way[i - 1]

                    # finally update the bit
                    m.d.sync += plru_bits[self.port.set].bit_select(total_bit_index, 1).eq(new_bit)

            # Compute the next way to replace
            # To do this, we basically do the opposite of what we did when a way gets accessed walk from the root down
            # to the leaf. Each layer will add one bit the the way to replace (next_replacement_o). At the first layer,
            # the next_replacement bit simply gets set to plru_bits[...][0]. At the following layers, use the previous
            # bits (next_replacement_o[self.num_ways_width-i:]) to compute the position we're currently at. Then use
            # that current position to compute the position of the left/right child, depending on what the current bit
            # is. With this new position, we can lookup the new bit for next_replacement_o[self.num_ways_width - 1 - i].
            for i in range(self.num_ways_width):
                # the previous next_replacement bits indicate the index of the current bit within the current row/layer
                index_within_layer = policy_candidate[self.num_ways_width - i :]
                # the index of the first bit inside this layer is just the number of nodes in the previous layers
                index_of_first_bit = 2**i - 1
                # if we add those two together, we get the total index
                total_bit_index = index_within_layer + index_of_first_bit

                # now assign the plru_bits bit at that position to the next_replacement bit
                m.d.comb += policy_candidate[self.num_ways_width - 1 - i].eq(
                    plru_bits[self.port.set].bit_select(total_bit_index, 1)
                )
        elif self.policy == ReplacementPolicies.PLRU_MRU:
            mru_bits = Array([Signal(self.num_ways) for _ in range(self.num_sets)])

            # Update the mru bits when a way gets accessed
            with m.If(self.port.access):
                with m.If((mru_bits[self.port.set] | 1 << self.port.way).all()):
                    # If all the other bits are 1, clear the other bits and set this bit
                    m.d.sync += mru_bits[self.port.set].eq(1 << self.port.way)
                with m.Else():
                    # Else just set this bit
                    m.d.sync += mru_bits[self.port.set].eq(mru_bits[self.port.set] | (1 << self.port.way))

            # Compute the next way to replace
            # Simply priority encode the negated bits
            # Doing this in reverse should not really make a difference, but
            # the way to be replaced first will be 0, which is consistent with
            # the other policies
            for i in reversed(range(self.num_ways)):
                with m.If(~mru_bits[self.port.set][i]):
                    m.d.comb += policy_candidate.eq(i)
        elif self.policy == ReplacementPolicies.LRU:
            # for each set, create num_ways fields that indicate the age of the field
            # initialize the ages so that way 0 has the highest age
            lru_fields = Array(
                [
                    Array([Signal(range(self.num_ways), init=(self.num_ways - 1 - j)) for j in range(self.num_ways)])
                    for i in range(self.num_sets)
                ]
            )

            # Update the age fields when a way gets accessed
            with m.If(self.port.access):
                accessed_age = lru_fields[self.port.set][self.port.way]
                # Increment the age of all younger fields
                for age_field in lru_fields[self.port.set]:
                    with m.If(age_field < accessed_age):
                        m.d.sync += age_field.eq(age_field + 1)

                # Set the accessed field's age to 0
                m.d.sync += accessed_age.eq(0)

            # Compute the next way to replace
            for i, age_field in enumerate(lru_fields[self.port.set]):
                with m.If(age_field == self.num_ways - 1):
                    m.d.comb += policy_candidate.eq(i)

        # Occupancy updates. An invalidation frees a block, a cancellation frees a
        # reservation. A reservation marks a block as occupied for the policy while
        # its data is still in flight. A real access or replacement commits the
        # block. These do not touch the policy age/tree state on their own; only
        # the access/replace signals do.
        with m.If(self.port.invalidate):
            m.d.sync += status_bits[self.port.set].word_select(self.port.way, 2).eq(BlockStatus.EMPTY)
        with m.Elif(self.port.cancel):
            # Only an in-flight reservation can be cancelled
            with m.If(status_of(self.port.way) == BlockStatus.RESERVED):
                m.d.sync += status_bits[self.port.set].word_select(self.port.way, 2).eq(BlockStatus.EMPTY)
        with m.Elif(self.port.reserve):
            m.d.sync += status_bits[self.port.set].word_select(self.port.way, 2).eq(BlockStatus.RESERVED)
        with m.Elif(self.port.fill):
            m.d.sync += status_bits[self.port.set].word_select(self.port.way, 2).eq(BlockStatus.OCCUPIED)
        with m.Elif(self.port.replace):
            # A genuine replacement puts a real block into this way
            m.d.sync += status_bits[self.port.set].word_select(self.port.way, 2).eq(BlockStatus.OCCUPIED)
        with m.Elif(self.port.access):
            # An access that goes through the data path proves the block is present
            m.d.sync += status_bits[self.port.set].word_select(self.port.way, 2).eq(BlockStatus.OCCUPIED)

        # Occupancy view of the selected set
        empty_mask = Signal(self.num_ways)
        for way in range(self.num_ways):
            m.d.comb += empty_mask[way].eq(status_of(way) == BlockStatus.EMPTY)
            m.d.comb += self.port.occupied_bits[way].eq(status_of(way) == BlockStatus.OCCUPIED)

        # Lowest free way. This is stable as long as no block is admitted, unlike
        # the policy candidate which follows the access history. The default keeps
        # the output fully driven when the selected set is already full.
        m.d.comb += self.port.empty_way.eq(0)
        for way in reversed(range(self.num_ways)):
            with m.If(empty_mask[way]):
                m.d.comb += self.port.empty_way.eq(way)

        m.d.comb += self.port.empty_available.eq(empty_mask.any())
        m.d.comb += self.port.policy_candidate.eq(policy_candidate)
        m.d.comb += self.port.policy_candidate_status.eq(status_of(policy_candidate))

        # A miss prefers a free block. If the policy candidate is free, it is used
        # (this keeps the original allocation order); if the candidate is already
        # occupied while free blocks exist, the lowest free block is used instead
        # so that no dirty block has to be written back needlessly.
        selected_way = Signal(range(self.num_ways))
        m.d.comb += selected_way.eq(
            Mux(
                empty_mask.any(),
                Mux(status_of(policy_candidate) == BlockStatus.EMPTY, policy_candidate, self.port.empty_way),
                policy_candidate,
            )
        )
        m.d.comb += self.port.next_replacement.eq(selected_way)
        m.d.comb += self.port.next_replacement_status.eq(status_of(selected_way))
        m.d.comb += self.port.selected_way.eq(selected_way)
        m.d.comb += self.port.selected_status.eq(status_of(selected_way))

        return m
