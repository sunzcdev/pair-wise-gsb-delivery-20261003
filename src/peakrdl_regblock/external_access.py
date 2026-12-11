from typing import TYPE_CHECKING, List

from systemrdl.node import RegNode
from systemrdl.walker import RDLListener, RDLWalker, WalkerAction

if TYPE_CHECKING:
    from systemrdl.node import AddrmapNode, AddressableNode
    from .exporter import RegblockExporter


class ExternalAccessTracker(RDLListener):
    """
    Generates logic that keeps track of the attributes of an in-flight external
    access.

    Since external components are allowed to have arbitrary response latency,
    an access to an external register or block may remain outstanding for an
    extended number of cycles. While such an access is in-flight, its target,
    direction and access width are captured and presented on the module's
    ``external_access_*`` outputs. This allows the outstanding access to be
    traced back to the external object it belongs to, and distinguishes a slow
    external response from other outcomes such as accesses to unmapped
    addresses.

    The number of tracking bits scales with the number of external objects in
    the design. Since the regblock only issues one outstanding external
    transaction at a time, a single set of attribute registers is sufficient.
    """

    def __init__(self, exp: 'RegblockExporter') -> None:
        self.exp = exp

        # List of external objects that can be the target of an external access.
        # Each object gets assigned a bit in the external_access_target output.
        self.objects = [] # type: List[AddressableNode]

        if exp.ds.has_external_addressable:
            RDLWalker(unroll=True).walk(exp.ds.top_node, self)

            # Order target bits by address so that the bit mapping follows the
            # existing address map
            self.objects.sort(key=lambda node: (node.absolute_address, node.get_path()))

    @property
    def top_node(self) -> 'AddrmapNode':
        return self.exp.ds.top_node

    def enter_AddressableComponent(self, node: 'AddressableNode') -> WalkerAction:
        if node.external and (node != self.top_node):
            # Is an external register or external block.
            # Contents of external blocks are opaque: do not descend further.
            self.objects.append(node)
            return WalkerAction.SkipDescendants
        return WalkerAction.Continue

    @property
    def count(self) -> int:
        return len(self.objects)

    def get_strobe(self, index: int) -> str:
        node = self.objects[index]
        if isinstance(node, RegNode):
            strobe = self.exp.address_decode.get_access_strobe(node)
            if node.get_property('regwidth') > node.get_property('accesswidth'):
                # Wide registers are decoded using multiple sub-word strobes.
                # Reduce them to a single target bit.
                strobe = "|" + strobe
            return strobe
        return self.exp.address_decode.get_external_block_access_strobe(node)

    def get_implementation(self) -> str:
        lines = []
        lines.append("// Mapping of external_access_target bits:")
        for i, node in enumerate(self.objects):
            lines.append(f"//   [{i}] {node.get_path()}")
        for i in range(len(self.objects)):
            lines.append(f"assign external_access_req_strobe[{i}] = {self.get_strobe(i)};")
        return "\n".join(lines)
