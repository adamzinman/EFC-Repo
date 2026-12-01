"""Lay out user-defined DDTs for the M580 using Schneider manual 35006144."""
from dataclasses import dataclass

import xsyimport as planner


# (Modbus designator, Ignition data type, bytes)
HOLDING = {
    "INT": ("HR", "Int2", 2), "UINT": ("HRUS", "Int4", 2),
    "WORD": ("HRUS", "Int4", 2), "DINT": ("HRI", "Int4", 4),
    "UDINT": ("HRUI", "Int8", 4), "DWORD": ("HRUI", "Int8", 4),
    "REAL": ("HRF", "Float4", 4), "TIME": ("HRUI", "Int8", 4),
}


@dataclass(frozen=True)
class Member:
    path: tuple
    plc_type: str
    comment: str
    byte_offset: int
    code: str
    data_type: str
    width: int  # Modbus registers read by this point
    bit: int = None


@dataclass(frozen=True)
class Layout:
    size: int
    alignment: int
    members: tuple


def _align(offset, alignment):
    return (offset + alignment - 1) // alignment * alignment


class Layouts:
    """Compute byte footprints before emitting any Ignition tags."""

    def __init__(self, definitions):
        self.definitions = {name.casefold(): (name, members)
                            for name, members in definitions.items()}
        self.cache = {}

    def ddt(self, plc_type):
        """Return the declared DDT name or None, including for arrays of DDTs."""
        array = planner.ARRAY_RE.fullmatch(plc_type)
        if array:
            return self.ddt(array[3].strip())
        definition = self.definitions.get(plc_type.casefold())
        return definition[0] if definition else None

    def footprint(self, plc_type, stack=()):
        array = planner.ARRAY_RE.fullmatch(plc_type)
        if array:
            lower, upper = map(int, array.groups()[:2])
            size, alignment = self.footprint(array[3].strip(), stack)
            if lower > upper:
                raise ValueError("Invalid array bounds.")
            return (upper - lower + 1) * _align(size, alignment), alignment
        elementary = plc_type.upper()
        if elementary == "BOOL":
            return 1, 1
        if elementary in HOLDING:
            size = HOLDING[elementary][2]
            return size, size
        definition = self.definitions.get(plc_type.casefold())
        if definition:
            name = definition[0]
            if name in stack:
                raise ValueError("Recursive DDT %s." % name)
            layout = self.structure(name, stack)
            return layout.size, layout.alignment
        if planner.STRING_RE.fullmatch(plc_type):
            raise ValueError("%s storage stride and padding need confirmation for this controller." % plc_type)
        raise ValueError("Unsupported DDT member type %s." % plc_type)

    def structure(self, name, stack=()):
        if name in self.cache:
            return self.cache[name]
        if not planner.NAME_RE.fullmatch(name):
            raise ValueError("DDT name is not supported by the tag exporter.")
        declarations = self.definitions[name.casefold()][1]
        if not declarations:
            raise ValueError("DDT %s has no exported member declarations." % name)
        offset, structure_alignment = 0, 1
        members = []
        names = set()
        for member, plc_type, comment in declarations:
            if not planner.NAME_RE.fullmatch(member or "") or member.casefold() in names:
                raise ValueError("Invalid or duplicate member name %s in %s." % (member, name))
            names.add(member.casefold())
            try:
                size, alignment = self.footprint(plc_type, stack + (name,))
                offset = _align(offset, alignment)
                if offset + size > 2 * 65536:
                    raise ValueError("DDT exceeds the Modbus register range.")
                members.extend(self.points(plc_type, offset, (member,), comment))
            except ValueError as error:
                raise ValueError("%s.%s: %s" % (name, member, error)) from error
            offset += size
            structure_alignment = max(structure_alignment, alignment)
        layout = Layout(_align(offset, structure_alignment), structure_alignment, tuple(members))
        self.cache[name] = layout
        return layout

    def points(self, plc_type, offset, path, comment):
        array = planner.ARRAY_RE.fullmatch(plc_type)
        if array:
            lower, upper = map(int, array.groups()[:2])
            element = array[3].strip()
            size, alignment = self.footprint(element)
            stride = _align(size, alignment)
            for index in range(lower, upper + 1):
                yield from self.points(element, offset + (index - lower) * stride,
                                       path + ("_%d" % index,), comment)
        elif plc_type.upper() == "BOOL":
            # The low and high byte hold independent BOOLs, whose values are 0 or 1.
            yield Member(path, plc_type, comment, offset, "HR", "Boolean", 1, 8 * (offset % 2))
        elif plc_type.upper() in HOLDING:
            code, data_type, size = HOLDING[plc_type.upper()]
            yield Member(path, plc_type, comment, offset, code, data_type, size // 2)
        else:
            for member in self.structure(self.ddt(plc_type)).members:
                yield Member(path + member.path, member.plc_type, member.comment,
                             offset + member.byte_offset, member.code, member.data_type,
                             member.width, (8 * ((offset + member.byte_offset) % 2)
                                            if member.bit is not None else None))
