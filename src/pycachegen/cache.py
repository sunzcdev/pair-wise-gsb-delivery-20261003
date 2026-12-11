from amaranth import Module
from amaranth.lib import wiring
from amaranth.lib.wiring import In, Out

from .cache_config import InternalCacheConfig
from .cache_controller import CacheController
from .cache_directory import CacheDirectory
from .cache_store import CacheStore
from .refill_tracker import RefillTracker
from .replacement_policy import ReplacementPolicy
from .write_buffer import WriteBuffer


class Cache(wiring.Component):
    def __init__(self, config: InternalCacheConfig) -> None:
        """A module for creating and connecting all parts of the cache.

        This includes a CacheController, CacheStore, CacheDirectory, ReplacementPolicy and WriteBuffer.

        Args:
            config (InternalCacheConfig): Configuration of the cache.
        """
        self.config = config
        # Created here (and added as a submodule in elaborate()) so its status can be inspected before elaboration.
        self.refill_tracker = RefillTracker(config)

        super().__init__(
            {
                "fe": In(self.config.fe_signature),
                "hit_o": Out(1),
                "be": Out(self.config.be_signature),
                # Verifiable hit qualification and final tag of the line that is really readable.
                "qualified_hit_o": Out(1),
                "final_tag_o": Out(self.config.tag_width),
            }
        )

    def elaborate(self, platform) -> Module:
        m = Module()

        # Create CacheController and connect FE
        m.submodules.cache_controller = cache_controller = CacheController(self.config)
        wiring.connect(m, wiring.flipped(self.fe), cache_controller.fe)
        m.d.comb += self.hit_o.eq(cache_controller.hit_o)

        # Create CacheStore, CacheDirectory, ReplacementPolicy
        m.submodules.cache_store = cache_store = CacheStore(self.config)
        wiring.connect(m, cache_controller.store, cache_store.port)
        m.submodules.directory = directory = CacheDirectory(self.config)
        wiring.connect(m, cache_controller.directory, directory.port)
        m.submodules.repl_pol = repl_pol = ReplacementPolicy(self.config)
        wiring.connect(m, cache_controller.repl_pol, repl_pol.port)

        # Per-set refill/replacement tracking for verifiable hit qualification and final tags.
        m.submodules.refill_tracker = refill_tracker = self.refill_tracker
        wiring.connect(m, cache_controller.refill_tracker, refill_tracker.port)
        m.d.comb += [
            self.qualified_hit_o.eq(refill_tracker.port.qualified_hit),
            self.final_tag_o.eq(refill_tracker.port.final_tag),
        ]

        if self.config.write_buffer_size:
            # Create WriteBuffer and connect it to the CacheController and the BE
            m.submodules.write_buffer = write_buffer = WriteBuffer(
                signature=self.config.be_signature, depth=self.config.write_buffer_size
            )
            wiring.connect(m, cache_controller.be, write_buffer.fe)
            wiring.connect(m, write_buffer.be, wiring.flipped(self.be))
        else:
            # Connect the CacheController to the BE
            wiring.connect(m, cache_controller.be, wiring.flipped(self.be))

        return m
