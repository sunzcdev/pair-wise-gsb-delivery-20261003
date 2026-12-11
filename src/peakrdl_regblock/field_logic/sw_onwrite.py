from typing import TYPE_CHECKING, List, Optional

from systemrdl.rdltypes import OnWriteType

from .bases import NextStateConditional

if TYPE_CHECKING:
    from systemrdl.node import FieldNode

# TODO: implement sw=w1 "write once" fields

class _OnWrite(NextStateConditional):
    onwritetype: Optional[OnWriteType] = None
    def is_match(self, field: 'FieldNode') -> bool:
        return field.is_sw_writable and field.get_property('onwrite') == self.onwritetype

    def get_predicate(self, field: 'FieldNode') -> str:
        if field.parent.get_property('buffer_writes'):
            # Is buffered write. Use alternate strobe
            wstrb = self.exp.write_buffering.get_write_strobe(field)

            if field.get_property('swwe') or field.get_property('swwel'):
                # dereferencer will wrap swwel complement if necessary
                qualifier = self.exp.dereferencer.get_field_propref_value(field, 'swwe')
                return f"{wstrb} && {qualifier}"

            return wstrb
        else:
            # is regular register
            strb = self.exp.dereferencer.get_access_strobe(field)

            if field.get_property('swwe') or field.get_property('swwel'):
                # dereferencer will wrap swwel complement if necessary
                qualifier = self.exp.dereferencer.get_field_propref_value(field, 'swwe')
                return f"{strb} && decoded_req_is_wr && {qualifier}"

            return f"{strb} && decoded_req_is_wr"

    def get_assignments(self, field: 'FieldNode') -> List[str]:
        R = self.exp.field_logic.get_storage_identifier(field)

        if self.exp.field_logic.is_field_split_by_subwords(field):
            # Field spans multiple software-accessible sub-words of a wide,
            # non-buffered register. Apply the write action independently to
            # the slice of the field carried by each sub-word, gated by that
            # sub-word's own strobe. A single-sub-word access therefore updates
            # only its matching slice while every other slice is left at its
            # current (legal) value.
            lines = []
            for sidx in self.exp.field_logic.get_field_subword_idxs(field):
                fslice = self.exp.field_logic.get_field_subword_storage_bitslice(field, sidx)
                D = self.exp.field_logic.get_wr_data(field, sidx)
                S = self.exp.field_logic.get_wr_biten(field, sidx)
                sub_strb = self.exp.dereferencer.get_subword_strobe(field, sidx)
                rhs = self.get_onwrite_rhs(R + fslice, D, S)
                lines.append(f"if({sub_strb}) begin")
                lines.append(f"    next_c{fslice} = {rhs};")
                lines.append("end")
            lines.append("load_next_c = '1;")
            return lines

        # Field fits within a single sub-word. The subword idx can be derived
        # from either bit offset.
        accesswidth = field.parent.get_property("accesswidth")
        sidx = field.low // accesswidth

        D = self.exp.field_logic.get_wr_data(field, sidx)
        S = self.exp.field_logic.get_wr_biten(field, sidx)
        lines = [
            f"next_c = {self.get_onwrite_rhs(R, D, S)};",
            "load_next_c = '1;",
        ]
        return lines

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        raise NotImplementedError


#-------------------------------------------------------------------------------
class WriteOneSet(_OnWrite):
    comment = "SW write 1 set"
    onwritetype = OnWriteType.woset

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"{reg} | ({data} & {strb})"

class WriteOneClear(_OnWrite):
    comment = "SW write 1 clear"
    onwritetype = OnWriteType.woclr

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"{reg} & ~({data} & {strb})"

class WriteOneToggle(_OnWrite):
    comment = "SW write 1 toggle"
    onwritetype = OnWriteType.wot

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"{reg} ^ ({data} & {strb})"

class WriteZeroSet(_OnWrite):
    comment = "SW write 0 set"
    onwritetype = OnWriteType.wzs

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"{reg} | (~{data} & {strb})"

class WriteZeroClear(_OnWrite):
    comment = "SW write 0 clear"
    onwritetype = OnWriteType.wzc

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"{reg} & ({data} | ~{strb})"

class WriteZeroToggle(_OnWrite):
    comment = "SW write 0 toggle"
    onwritetype = OnWriteType.wzt

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"{reg} ^ (~{data} & {strb})"

class WriteClear(_OnWrite):
    comment = "SW write clear"
    onwritetype = OnWriteType.wclr

    def get_assignments(self, field: 'FieldNode') -> List[str]:
        if self.exp.field_logic.is_field_split_by_subwords(field):
            # Clear only the slice of the field carried by each accessed
            # sub-word. Other slices retain their current value.
            lines = []
            for sidx in self.exp.field_logic.get_field_subword_idxs(field):
                fslice = self.exp.field_logic.get_field_subword_storage_bitslice(field, sidx)
                sub_strb = self.exp.dereferencer.get_subword_strobe(field, sidx)
                lines.append(f"if({sub_strb}) begin")
                lines.append(f"    next_c{fslice} = '0;")
                lines.append("end")
            lines.append("load_next_c = '1;")
            return lines

        return [
            "next_c = '0;",
            "load_next_c = '1;",
        ]

class WriteSet(_OnWrite):
    comment = "SW write set"
    onwritetype = OnWriteType.wset

    def get_assignments(self, field: 'FieldNode') -> List[str]:
        if self.exp.field_logic.is_field_split_by_subwords(field):
            # Set only the slice of the field carried by each accessed sub-word.
            lines = []
            for sidx in self.exp.field_logic.get_field_subword_idxs(field):
                fslice = self.exp.field_logic.get_field_subword_storage_bitslice(field, sidx)
                sub_strb = self.exp.dereferencer.get_subword_strobe(field, sidx)
                lines.append(f"if({sub_strb}) begin")
                lines.append(f"    next_c{fslice} = '1;")
                lines.append("end")
            lines.append("load_next_c = '1;")
            return lines

        return [
            "next_c = '1;",
            "load_next_c = '1;",
        ]

class Write(_OnWrite):
    comment = "SW write"
    onwritetype = None

    def get_onwrite_rhs(self, reg: str, data: str, strb: str) -> str:
        return f"({reg} & ~{strb}) | ({data} & {strb})"
