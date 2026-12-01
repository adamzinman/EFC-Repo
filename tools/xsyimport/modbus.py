"""Map explicitly located Control Expert variables to Ignition Modbus driver tags."""
import re

import xsyimport as planner
from modbus_layout import HOLDING, Layouts

ADDRESS = re.compile(r"^%(MW|MD|MF|M)([0-9]+)(?:\.([0-9]+))?$", re.I)
BOOLEANS = {"BOOL", "EBOOL"}
HEADERS = ("XSY variable", "PLC type", "XSY address", "Status", "Ignition tag path",
           "Modbus area", "PLC offset", "Last offset", "Bit", "Ignition data type",
           "OPC item path", "Review notes", "PLC comment", "UDT definition", "DDT byte offset")


def _points(name, plc_type, address):
    """Return names and address descriptors, using PLC offsets before driver adjustment."""
    location = ADDRESS.fullmatch(address)
    if not location:
        raise ValueError("Unsupported address. Expected %M, %MW, %MW.bit, %MD or %MF.")
    area, start, bit = location.groups()
    area, start = area.upper(), int(start)
    bit = int(bit) if bit is not None else None

    array = planner.ARRAY_RE.fullmatch(plc_type)
    if array:
        lower, upper = map(int, array.groups()[:2])
        element = array[3].strip().upper()
        if lower > upper:
            raise ValueError("Invalid array bounds.")
    else:
        lower = upper = 0
        element = plc_type.upper()

    if area == "M" or bit is not None:
        if element not in BOOLEANS:
            raise ValueError("Coil and register-bit addresses require BOOL or EBOOL.")
        if bit is not None and (area != "MW" or bit > 15 or array):
            raise ValueError("Register-bit addressing requires a scalar %MWn.0 through %MWn.15.")
        designator, data_type, width = ("C" if bit is None else "HR", "Boolean", 1)
    else:
        if element not in HOLDING:
            raise ValueError("Unsupported scalar type or register encoding for %s." % element)
        designator, data_type, byte_width = HOLDING[element]
        width = byte_width // 2
        if ((area == "MF" and element != "REAL") or
                (area == "MD" and designator not in {"HRI", "HRUI"})):
            raise ValueError("PLC type does not match the %MD or %MF address.")
    if start + (upper - lower + 1) * width > 65536:
        raise ValueError("Address range exceeds the 16-bit Modbus offset range.")
    for index in range(lower, upper + 1):
        offset = start + (index - lower) * width
        leaf = "_%d" % index if array else name
        identity = "%s[%d]" % (name, index) if array else name
        yield identity, leaf, designator, data_type, offset, width, bit


def _item(prefix, code, register, bit):
    return "%s%s%s%s" % (prefix, code, register, "" if bit is None else ".%d" % bit)


def _definition(type_id, layout):
    children = []
    folders = {(): children}
    for member in layout.members:
        for depth in range(1, len(member.path)):
            path = member.path[:depth]
            if path not in folders:
                folders[path] = []
                folders[path[:-1]].append({"name": path[-1], "tagType": "Folder",
                                            "tags": folders[path]})
        binding = _item("{OPC Prefix}", member.code,
                        "{BaseAddress+%d}" % (member.byte_offset // 2), member.bit)
        folders[member.path[:-1]].append({
            "name": member.path[-1], "tagType": "AtomicTag", "valueSource": "opc",
            "dataType": member.data_type, "documentation": member.comment,
            "opcServer": {"bindType": "parameter", "binding": "{OPC Server}"},
            "opcItemPath": {"bindType": "parameter", "binding": binding},
        })
    return {"name": type_id, "tagType": "UdtType", "tags": children, "parameters": {
        "OPC Prefix": {"dataType": "String"}, "OPC Server": {"dataType": "String"},
        "BaseAddress": {"dataType": "Integer"},
    }}


def _ddt_instances(name, plc_type, address, layout):
    location = ADDRESS.fullmatch(address)
    if not location or location[1].upper() != "MW" or location[3] is not None:
        raise ValueError("DDTs require a whole-word %MW base address.")
    start = int(location[2])
    if start * 2 % layout.alignment:
        raise ValueError("DDT base is misaligned for its %d-byte layout." % layout.alignment)
    array = planner.ARRAY_RE.fullmatch(plc_type)
    if array:
        lower, upper = map(int, array.groups()[:2])
        if lower > upper or planner.ARRAY_RE.fullmatch(array[3].strip()):
            raise ValueError("Located DDT arrays must have one valid dimension.")
        if layout.size % 2:
            raise ValueError("Array elements with an odd byte stride need separate byte-phase layouts.")
        count = upper - lower + 1
    else:
        count = 1
    if start * 2 + count * layout.size > 2 * 65536:
        raise ValueError("Address range exceeds the 16-bit Modbus offset range.")
    if array:
        for index in range(lower, upper + 1):
            yield ("Other/" + name, "_%d" % index, "%s[%d]" % (name, index),
                   start + (index - lower) * (layout.size // 2))
    else:
        yield "Other", name, name, start


def _record(rows, occupied, row):
    rows.append(row)
    area, offset, end, bit = row[5:9]
    for word in range(offset, end + 1):
        aliases = occupied.setdefault((area, word), [])
        for prior in aliases:
            if bit is None or prior[8] is None or prior[8] == bit:
                prior[3] = row[3] = "Overlap"
                prior[11] = row[11] = "Review overlapping addresses before use."
        aliases.append(row)


def _append_ddt(result, rows, occupied, name, plc_type, address, comment, layout,
                type_id, prefix, opc_server, first_address):
    for folder, leaf, identity, base in _ddt_instances(name, plc_type, address, layout):
        result.tag_create.append((folder, {
            "name": leaf, "tagType": "UdtInstance", "typeId": type_id,
            "documentation": comment,
            "parameters": {
                "OPC Prefix": {"dataType": "String", "value": prefix},
                "OPC Server": {"dataType": "String", "value": opc_server},
                "BaseAddress": {"dataType": "Integer", "value": base + first_address},
            },
        }))
        for member in layout.members:
            register = base + member.byte_offset // 2
            item = _item(prefix, member.code, register + first_address, member.bit)
            row = [".".join((identity,) + member.path), member.plc_type, address, "Mapped",
                   "/".join((folder, leaf) + member.path), "Holding register",
                   register, register + member.width - 1, member.bit, member.data_type,
                   item, "", member.comment, type_id, member.byte_offset]
            _record(rows, occupied, row)


def plan(data, opc_server, device, unit_id=None, first_address=1):
    """Return an Ignition plan and workbook rows from the same address assignments."""
    device = device.strip()
    if not opc_server.strip() or not device or any(c in device for c in "[]\r\n"):
        raise planner.ImportRefused("Enter an OPC server name and an Ignition Modbus device name.")
    if unit_id is not None and not 0 <= unit_id <= 255:
        raise planner.ImportRefused("Modbus unit ID must be 0 through 255.")
    if first_address not in (0, 1):
        raise planner.ImportRefused("The Ignition address for PLC offset zero must be 0 or 1.")

    opc_server = opc_server.strip()
    model = planner.parse(data, require_hmi_attributes=False)
    layouts = Layouts(model.ddts)
    emitted = set()
    result = planner.Plan()
    result.variables_total = model.total
    result.variables_hmi = len(model.hmi)
    result.variables_addressed = len(model.locations)
    rows = []
    occupied = {}
    prefix = "[%s]" % device
    if unit_id is not None:
        prefix += "%d." % unit_id

    for name, plc_type, comment, address in model.locations:
        try:
            if not planner.NAME_RE.fullmatch(name or ""):
                raise ValueError("Variable name is not supported by the tag exporter.")
            if plc_type in model.fbs or plc_type.upper().startswith(("DFB_", "T_U_")):
                raise ValueError("DFB and x80 I/O card variables are excluded.")
            ddt_name = layouts.ddt(plc_type)
            if ddt_name:
                layout = layouts.structure(ddt_name)
                type_id = ddt_name + "_MB"
                _append_ddt(result, rows, occupied, name, plc_type, address, comment, layout,
                            type_id, prefix, opc_server, first_address)
                if type_id not in emitted:
                    result.udt_create.append(("", _definition(type_id, layout)))
                    emitted.add(type_id)
                continue
            for identity, leaf, code, data_type, offset, width, bit in _points(name, plc_type, address):
                area = "Coil" if code == "C" else "Holding register"
                folder = "Other" if identity == name else "Other/" + name
                item = _item(prefix, code, offset + first_address, bit)
                result.tag_create.append((folder, {
                    "name": leaf, "tagType": "AtomicTag", "valueSource": "opc",
                    "opcServer": opc_server, "opcItemPath": item,
                    "dataType": data_type, "documentation": comment,
                }))
                row = [identity, plc_type, address, "Mapped", folder + "/" + leaf, area,
                       offset, offset + width - 1, bit, data_type, item, "", comment]
                _record(rows, occupied, row)
        except ValueError as error:
            result.skipped.append((name, str(error)))
            rows.append([name, plc_type, address, "Skipped", "", "", None, None, None,
                         "", "", str(error), comment])
    return result, rows
