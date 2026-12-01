"""Map explicitly located Control Expert variables to Ignition Modbus driver tags."""
import re

import xsyimport as planner

ADDRESS = re.compile(r"^%(MW|MD|MF|M)([0-9]+)(?:\.([0-9]+))?$", re.I)
REGISTERS = {
    "INT": ("HR", "Int2", 1), "UINT": ("HRUS", "Int4", 1),
    "WORD": ("HRUS", "Int4", 1), "DINT": ("HRI", "Int4", 2),
    "UDINT": ("HRUI", "Int8", 2), "DWORD": ("HRUI", "Int8", 2),
    "REAL": ("HRF", "Float4", 2), "TIME": ("HRUI", "Int8", 2),
}
BOOLEANS = {"BOOL", "EBOOL"}
HEADERS = ("XSY variable", "PLC type", "XSY address", "Status", "Ignition tag path",
           "Modbus area", "PLC offset", "Last offset", "Bit", "Ignition data type",
           "OPC item path", "Review notes", "PLC comment")


def _points(name, plc_type, address):
    """Return names and address descriptors, using PLC offsets before driver adjustment."""
    if not address:
        raise ValueError("No topologicalAddress in the XSY.")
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
        if element not in REGISTERS:
            raise ValueError("Type has no verified register layout. DDTs need a verified member map.")
        designator, data_type, width = REGISTERS[element]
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


def plan(data, opc_server, device, unit_id=None, first_address=1):
    """Return an Ignition plan and workbook rows from the same address assignments."""
    device = device.strip()
    if not opc_server.strip() or not device or any(c in device for c in "[]\r\n"):
        raise planner.ImportRefused("Enter an OPC server name and an Ignition Modbus device name.")
    if unit_id is not None and not 0 <= unit_id <= 255:
        raise planner.ImportRefused("Modbus unit ID must be 0 through 255.")
    if first_address not in (0, 1):
        raise planner.ImportRefused("The Ignition address for PLC offset zero must be 0 or 1.")

    model = planner.parse(data)
    result = planner.Plan()
    result.variables_total = model.total
    result.variables_hmi = len(model.hmi)
    rows = []
    occupied = {}
    prefix = "[%s]" % device
    if unit_id is not None:
        prefix += "%d." % unit_id

    for name, plc_type, comment, address, hmi in model.locations:
        if not hmi:
            if address:
                rows.append([name, plc_type, address, "Excluded", "", "", None, None, None,
                             "", "", "HMI flag is not -1.", comment])
            continue
        try:
            if not planner.NAME_RE.fullmatch(name or ""):
                raise ValueError("Variable name is not supported by the tag exporter.")
            if plc_type in model.fbs or plc_type.upper().startswith(("DFB_", "T_U_")):
                raise ValueError("DFB and x80 I/O card variables are excluded.")
            for identity, leaf, code, data_type, offset, width, bit in _points(name, plc_type, address):
                area = "Coil" if code == "C" else "Holding register"
                folder = "Other" if identity == name else "Other/" + name
                item = "%s%s%d" % (prefix, code, offset + first_address)
                if bit is not None:
                    item += ".%d" % bit
                result.tag_create.append((folder, {
                    "name": leaf, "tagType": "AtomicTag", "valueSource": "opc",
                    "opcServer": opc_server.strip(), "opcItemPath": item,
                    "dataType": data_type, "documentation": comment,
                }))
                row = [identity, plc_type, address, "Mapped", folder + "/" + leaf, area,
                       offset, offset + width - 1, bit, data_type, item, "", comment]
                rows.append(row)
                for word in range(offset, offset + width):
                    aliases = occupied.setdefault((area, word), [])
                    for prior in aliases:
                        if bit is None or prior[8] is None or prior[8] == bit:
                            prior[3] = row[3] = "Overlap"
                            prior[11] = row[11] = "Review overlapping addresses before use."
                    aliases.append(row)
        except ValueError as error:
            result.skipped.append((name, str(error)))
            rows.append([name, plc_type, address, "Skipped", "", "", None, None, None,
                         "", "", str(error), comment])
    return result, rows
