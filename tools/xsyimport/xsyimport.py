# -*- coding: utf-8 -*-
"""Control Expert V16.2 .XSY -> Ignition 8.1 tag planner.

Pure logic: no system.* calls, so the same file runs in Jython 2.7 (gateway
scripting project, as efc/xsyimport.py) and in CPython (tests).

    plan(xsy_bytes, tag_tree, types_tree, options) -> Plan

Nothing is written here. gateway.py applies a Plan with system.tag.configure.
Rules: docs/xsy-tag-import-strategy.md, shared interface contract v1.0.

Each project has its own tag provider: no line folder. Tag paths are relative to the provider root, UDT
definitions are written flat at the root of _types_, and new tags are grouped into folders by UDT type.

Policy:
  * only variables marked IsVariableHMI="-1" are eligible; DFBs and x80 card types are skipped
  * an existing UDT gets new members added; old members are never deleted, only reported
  * duplicates, tags no longer in the PLC and possible renames are reported, never changed
"""
import re
import xml.etree.ElementTree as ET

try:  # Jython 2.7 uses unicode; CPython 3 uses str
    STRING_TYPES = (basestring,)  # noqa: F821
except NameError:
    STRING_TYPES = (str,)

from library_types import LIBRARY_TYPES

VERSION = "1.2.0"
HMI_ATTR = "IsVariableHMI"
PARAM_PREFIX = "OPC Prefix"
PARAM_SERVER = "OPC Server"
PARAM_TAG = "Tag"
DEFAULT_PREFIX = "ns=2;s=0:"
DEFAULT_GROUP = "Other"      # folder for atomic tags and for UDT types no group matches
ITEM_PATH = "{OPC Prefix}{Tag}.{TagName}"

# Control Expert elementary type -> Ignition dataType. The first block is contract v1.0.
# BYTE/SINT/USINT/LREAL/LINT follow tools/ddtsync; BYTE -> Int2 keeps unsigned 8-bit values.
ELEMENTARY = {
    "BOOL": "Boolean", "EBOOL": "Boolean",
    "INT": "Int2", "SINT": "Int1", "BYTE": "Int2", "USINT": "Int2",
    "UINT": "Int4", "WORD": "Int4", "DINT": "Int4", "LINT": "Int8",
    "UDINT": "Int8", "DWORD": "Int8",
    "REAL": "Float4", "LREAL": "Float8",
    "TIME": "Int4", "DT": "DateTime",
}
ARRAY_OF = {  # Ignition array dataType for each element dataType
    "Boolean": "BooleanArray", "Int1": "Int1Array", "Int2": "Int2Array", "Int4": "Int4Array",
    "Int8": "Int8Array", "Float4": "Float4Array", "Float8": "Float8Array", "String": "StringArray",
    "DateTime": "DateTimeArray",
}
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
STRING_RE = re.compile(r"^STRING(\[\d+\])?$", re.I)
ARRAY_RE = re.compile(r"^ARRAY\s*\[\s*(-?\d+)\s*\.\.\s*(-?\d+)\s*\]\s*OF\s+(.+)$", re.I)

# Ordered (regex, folder) pairs. The regex is matched (re.match, case-sensitive) against a UDT type name.
# The first match wins.
GROUPS = [
    (r"^(T_AI|DDT_Process_Value|AI_Sensors|PV_.*)$", "Process Values"),
    (r"^(T_Motor|T_VFD)$", "Motors"),
    (r"^(T_DValve|T_CValve|DDT_Valve|Valve)$", "Valves"),
    (r"^(T_DI|DI_Sensors|DDT_Discrete)$", "Digital Inputs"),
    (r"^(T_PumpDS|T_PumpProt|T_DosePump|Vacuum)$", "Pumps"),
    (r"^(T_Station|DDT_Station|FillStn)$", "Stations"),
    (r"^(T_Scale|DDT_Scale|Scale)$", "Scales"),
    (r"^T_Tank$", "Tanks"),
    (r"^(T_Heater|T_HeatEx)$", "Heaters"),
    (r"^T_Compressor$", "Compressors"),
    (r"^(DDT_Device|DevCtrl)$", "Devices"),
    (r"^(DDT_Seq|T_Phase)$", "Sequences"),
    (r"^Setpoint$", "Setpoints"),
    (r"^(Unit|T_Unit)$", "Units"),
    (r"^Variables", "Variables"),
]

DEFAULTS = {
    "opcServer": None,          # required: the OPC UA connection name, asked at run time
    "prefix": DEFAULT_PREFIX,   # OPC item prefix for elementary tags and UDT members
    "groups": GROUPS,           # ordered (regex, folder) pairs: UDT type name -> folder under the provider root
    "library": None,            # library layouts; defaults to library_types.LIBRARY_TYPES
    "layouts": None,            # extra layout files (bytes) for types the export does not define
}


class ImportRefused(Exception):
    """Inputs that must not be imported at all (never a per-variable problem)."""


# --------------------------------------------------------------------------- XSY

class _Skip(Exception):
    """A type or variable that cannot be built. Raised, caught, and reported as a skip."""


class Model(object):
    def __init__(self):
        self.ddts = {}      # DDT name -> [(member, typeName, comment)]
        self.fbs = {}       # FB type name -> [(member, typeName, comment)] (inputs, outputs, public)
        self.hmi = []       # [(variable, typeName, comment)] for HMI-flagged top-level variables
        self.locations = []  # (name, type, comment, topologicalAddress) for located variables
        self.total = 0
        self.flagged = 0    # variables that carry the HMI attribute at all, any value
        self.from_layout = set()   # type names defined only by a layout file


def _comment(el):
    c = el.find("comment")
    return (c.text or "").strip() if c is not None and c.text else ""


def _members(el):
    if el is None:
        return []
    return [(v.get("name"), (v.get("typeName") or "").strip(), _comment(v))
            for v in el.findall("variables")]


def _definitions(root, model):
    for s in root.findall("DDTSource"):
        model.ddts[s.get("DDTName")] = _members(s.find("structure"))
    for f in root.findall("FBSource"):
        mem = []
        for sec in ("inputParameters", "outputParameters", "publicLocalVariables"):
            mem.extend(_members(f.find(sec)))
        model.fbs[f.get("nameOfFBType")] = mem


def parse(data, require_hmi_attributes=True):
    """Parse type definitions, HMI-flagged variables and explicitly located variables."""
    root = ET.fromstring(data)
    if root.tag != "VariablesExchangeFile":
        raise ImportRefused("not a Control Expert variables export (root is %s)" % root.tag)
    m = Model()
    _definitions(root, m)
    db = root.find("dataBlock")
    for v in (db.findall("variables") if db is not None else []):
        m.total += 1
        attrs = [a for a in v.findall("attribute") if a.get("name") == HMI_ATTR]
        if attrs:
            m.flagged += 1
        hmi = any(a.get("value") == "-1" for a in attrs)
        name, plc_type, comment = v.get("name"), (v.get("typeName") or "").strip(), _comment(v)
        address = (v.get("topologicalAddress") or "").strip()
        if address:
            m.locations.append((name, plc_type, comment, address))
        if hmi:
            m.hmi.append((name, plc_type, comment))
    if require_hmi_attributes and m.total and m.flagged == 0:
        raise ImportRefused("export has no %s attributes; re-export with attributes included. "
                            "Refusing to import every variable." % HMI_ATTR)
    return m


def _add_layouts(model, layouts):
    """Layout files (any Control Expert export or DDT exchange file) supply types the export lacks."""
    for data in layouts or []:
        root = ET.fromstring(data)
        extra = Model()
        _definitions(root, extra)
        for name, mem in list(extra.ddts.items()) + list(extra.fbs.items()):
            if name not in model.ddts and name not in model.fbs:
                (model.ddts if name in extra.ddts else model.fbs)[name] = mem
                model.from_layout.add(name)


def _layout_diff(name, exp, lib):
    """Differences between the export's layout for a type and the EFCLib v1 layout."""
    out = []
    ex = dict((m[0], m[1]) for m in exp)
    lb = dict((m[0], m[1]) for m in lib)
    for m in lib:
        if m[0] not in ex:
            out.append((name, "member %s in EFCLib v1, not in export" % m[0]))
        elif ex[m[0]].replace(" ", "") != m[1].replace(" ", ""):
            out.append((name, "member %s is %s in export, %s in EFCLib v1" % (m[0], ex[m[0]], m[1])))
    for m in exp:
        if m[0] not in lb:
            out.append((name, "member %s in export, not in EFCLib v1" % m[0]))
    return out


def _add_library(model, library):
    """EFCLib v1 layouts win over the export and any layout file. Returns the differences for the report."""
    diffs = []
    for name, entry in (library or {}).items():
        if entry.get("confidence") != "confirmed":
            continue
        lib = [(m[0], m[1], m[2]) for m in entry["members"]]
        exp = model.ddts.get(name) or model.fbs.get(name)
        if exp is not None and name not in model.from_layout:
            diffs.extend(_layout_diff(name, exp, lib))
        model.ddts[name] = lib
        model.fbs.pop(name, None)
        model.from_layout.discard(name)
    return diffs


# --------------------------------------------------------------------- type rules

_ARRAY_RE = re.compile(r"^ARRAY\s*\[(.+?)\]\s*OF\s+(.+)$", re.I)
_RANGE_RE = re.compile(r"^\s*(-?\d+)\s*\.\.\s*(-?\d+)\s*$")


def _elem(t):
    if STRING_RE.match(t):
        return "String"
    return ELEMENTARY.get(t.upper())


def _classify(tn, model):
    """-> ('elem', dataType) | ('array', (lo, hi, element type name)) | ('udt', type name). Raises _Skip.

    Multi-dimensional arrays are read as arrays of arrays: ARRAY[1..2,1..3] OF T -> ARRAY[1..2] OF ARRAY[1..3] OF T.
    """
    m = _ARRAY_RE.match(tn)
    if m:
        dims = [d.strip() for d in m.group(1).split(",")]
        ranges = []
        for d in dims:
            r = _RANGE_RE.match(d)
            if not r:
                raise _Skip("array %s: dimension %r not readable" % (tn, d))
            lo, hi = int(r.group(1)), int(r.group(2))
            if hi < lo:
                raise _Skip("array %s has an empty range" % tn)
            ranges.append((lo, hi))
        elem = m.group(2).strip()
        if len(dims) > 1:
            elem = "ARRAY[%s] OF %s" % (",".join(dims[1:]), elem)
        return "array", (ranges[0][0], ranges[0][1], elem)
    dt = _elem(tn)
    if dt:
        return "elem", dt
    if tn in model.fbs or tn.upper().startswith("DFB_"):
        raise _Skip("DFB type %s is excluded from the import" % tn)
    if tn.upper().startswith("T_U_"):
        raise _Skip("x80 I/O card type %s is excluded from the import" % tn)
    if tn in model.ddts:
        return "udt", tn
    raise _Skip("type %s is not elementary and not defined in the export, a layout file or EFCLib v1" % tn)


def _atomic(name, dt, comment, suffix):
    """Atomic member/tag binding. suffix is the path below the owning Tag (the member name for a plain member)."""
    binding = ITEM_PATH if suffix == name else "{OPC Prefix}{Tag}.%s" % suffix
    return {"name": name, "tagType": "AtomicTag", "valueSource": "opc", "dataType": dt,
            "opcServer": {"bindType": "parameter", "binding": "{OPC Server}"},
            "opcItemPath": {"bindType": "parameter", "binding": binding},
            "documentation": comment}


def _nested(name, type_id, comment, suffix):
    return {"name": name, "tagType": "UdtInstance", "typeId": type_id,
            "parameters": {
                PARAM_PREFIX: {"dataType": "String", "value": {"bindType": "parameter", "binding": "{OPC Prefix}"}},
                PARAM_SERVER: {"dataType": "String", "value": {"bindType": "parameter", "binding": "{OPC Server}"}},
                PARAM_TAG: {"dataType": "String", "value": {"bindType": "parameter", "binding": "{Tag}.%s" % suffix}}},
            "documentation": comment}


class _Types(object):
    """UDT definitions for every DDT the import can reach. Built once per type, nested types first."""

    def __init__(self, model, prefix):
        self.model = model
        self.prefix = prefix
        self.done = {}              # type name -> (udt json or None, reason or None)
        self.order = []             # successfully built names, nested types first

    def udt(self, name, stack=()):
        if name in self.done:
            return self.done[name]
        if name in stack:
            return None, "recursive type %s" % name
        members = self.model.ddts[name] if name in self.model.ddts else self.model.fbs[name]
        tags, problem = [], None
        for mname, tn, comment in members:
            if not NAME_RE.match(mname or ""):
                problem = "member %s has a name Ignition does not allow" % mname
                break
            try:
                tags.append(self.member(mname, tn, comment, mname, stack + (name,)))
            except _Skip as e:
                problem = "member %s: %s" % (mname, e)
                break
        if problem:
            res = (None, problem)
        else:
            res = ({"name": name, "tagType": "UdtType",
                    "parameters": {
                        PARAM_PREFIX: {"dataType": "String", "value": self.prefix},
                        PARAM_SERVER: {"dataType": "String"},
                        PARAM_TAG: {"dataType": "String"}},
                    "tags": tags}, None)
        self.done[name] = res
        if res[0] is not None and name not in self.order:
            self.order.append(name)
        return res

    def buildable(self, tn, stack=()):
        """(True, None) when a tag or member of this type can be built; otherwise (False, reason)."""
        try:
            kind, val = _classify(tn, self.model)
        except _Skip as e:
            return False, str(e)
        if kind == "elem":
            return True, None
        if kind == "array":
            lo, hi, et = val
            ek, ev = _classify(et, self.model) if not _ARRAY_RE.match(et) else ("array", None)
            if ek == "elem" and ev not in ARRAY_OF:
                return False, "array of %s is not mapped" % ev
            return self.buildable(et, stack)
        js, why = self.udt(val, stack)
        return js is not None, why

    def member(self, name, tn, comment, suffix, stack):
        """One UDT member (or one element of an array member). suffix is its path below the owning Tag."""
        kind, val = _classify(tn, self.model)
        if kind == "elem":
            return _atomic(name, val, comment, suffix)
        if kind == "array":
            lo, hi, et = val
            ek, ev = _classify(et, self.model) if not _ARRAY_RE.match(et) else ("array", None)
            if ek == "elem":
                if ev not in ARRAY_OF:
                    raise _Skip("array of %s is not mapped" % ev)
                return _atomic(name, ARRAY_OF[ev], comment, suffix)
            children = [self.member("_%d" % i, et, comment, "%s[%d]" % (suffix, i), stack)
                        for i in range(lo, hi + 1)]
            return {"name": name, "tagType": "Folder", "tags": children}
        sub, why = self.udt(val, stack)
        if sub is None:
            raise _Skip(why)
        return _nested(name, val, comment, suffix)


# ----------------------------------------------------------------- existing state

def _binding_text(v):
    return v if isinstance(v, STRING_TYPES) else None


def _pval(v):
    if isinstance(v, dict):
        v = v.get("value")
    return v if isinstance(v, STRING_TYPES) else None


def _plc_key(item):
    """Last segment of an OPC item path: 'nsu=...;s=0:PT101' and 'ns=2;s=0:PT101' -> 'PT101'."""
    m = re.search(r"([^:;=]+)$", item or "")
    return m.group(1) if m else None


def records(nodes, base=""):
    """Flatten a getConfiguration() tree under `base` ("" = the provider root, so paths are relative to it).

    'top' is False for anything inside a UDT instance. 'parent' is the folder path the node sits in.
    """
    out = []

    def walk(items, parent, in_udt):
        for n in items or []:
            name = n.get("name")
            if not name:
                continue
            path = parent + "/" + name if parent else name
            tt = n.get("tagType")
            out.append({"path": path, "parent": parent, "name": name, "tagType": tt, "typeId": n.get("typeId"),
                        "dataType": n.get("dataType"),
                        "opcItemPath": _binding_text(n.get("opcItemPath")),
                        "documentation": n.get("documentation") or "",
                        "params": n.get("parameters") or {}, "top": not in_udt})
            if tt in ("Folder", "UdtInstance"):
                walk(n.get("tags"), path, in_udt or tt == "UdtInstance")

    walk(nodes, base, False)
    return out


def types_index(nodes):
    """Index flat UDT definitions by name."""
    return {node["name"]: node for node in nodes or [] if node.get("tagType") == "UdtType"}


def _last(path):
    return (path or "").rsplit("/", 1)[-1]


# ------------------------------------------------------------------------- plan

class Plan(object):
    def __init__(self):
        self.udt_create = []    # ("" = _types_ root, udt json), nested types first
        self.udt_extend = []    # (type name, [member json]) new members added to an existing UDT
        self.udt_stale = []     # (type name, member) in Ignition, not in the PLC: kept and reported
        self.udt_diff = []      # (type name, member, message): reported, not changed
        self.udt_skipped = []   # (type name, reason)
        self.tag_create = []    # (folder relative to the provider root, tag json)
        self.tag_update = []    # retained for callers; existing tags are never updated
        self.variables_total = 0
        self.variables_hmi = 0
        self.variables_addressed = None
        self.exists = []        # (variable or element, path): already in Ignition, nothing to do
        self.conflicts = []     # (variable, message): reported, not changed
        self.duplicates = []    # (PLC identity, [paths]): reported, not changed
        self.not_in_plc = []    # (PLC identity, path): kept, reported
        self.renames = []       # (old path, new name): possible rename, reported
        self.skipped = []       # (variable, reason)
        self.library = []       # (type, message): export layout differs from EFCLib v1; EFCLib used

    def counts(self):
        counts = {"udt_create": len(self.udt_create), "udt_extend": len(self.udt_extend),
                "udt_stale": len(self.udt_stale), "udt_diff": len(self.udt_diff),
                "udt_skipped": len(self.udt_skipped), "tag_create": len(self.tag_create),
                "tag_update": len(self.tag_update), "exists": len(self.exists),
                "conflicts": len(self.conflicts), "duplicates": len(self.duplicates),
                "not_in_plc": len(self.not_in_plc), "renames": len(self.renames),
                "library_diffs": len(self.library), "skipped": len(self.skipped),
                "variables_total": self.variables_total, "variables_hmi": self.variables_hmi,
                "variables_excluded": self.variables_total - self.variables_hmi}
        if self.variables_addressed is not None:
            counts["variables_addressed"] = self.variables_addressed
            counts["variables_excluded"] = self.variables_total - self.variables_addressed
        return counts

    def is_noop(self):
        return not (self.udt_create or self.udt_extend or self.tag_create or self.tag_update)


def _plan_members(plan, type_name, folder, current, desired):
    """Add missing members under their immediate parent, including members in folders."""
    current_by_name = {member["name"]: member for member in current if member.get("name")}
    desired_names = {member["name"] for member in desired}
    missing = []
    for member in desired:
        name = member["name"]
        path = folder + "/" + name if folder else name
        existing = current_by_name.get(name)
        if existing is None:
            missing.append(member)
            continue
        tag_type = member["tagType"]
        if existing.get("tagType") != tag_type:
            plan.udt_diff.append((type_name, path, "tag kind %s in Ignition, %s in PLC; kept" %
                                  (existing.get("tagType"), tag_type)))
        elif tag_type == "Folder":
            _plan_members(plan, type_name, path, existing.get("tags") or [], member["tags"])
        elif tag_type == "AtomicTag" and existing.get("dataType") != member["dataType"]:
            plan.udt_diff.append((type_name, path, "dataType %s in Ignition, %s in PLC; kept" %
                                  (existing.get("dataType"), member["dataType"])))
        elif tag_type == "UdtInstance" and _last(existing.get("typeId")) != _last(member["typeId"]):
            plan.udt_diff.append((type_name, path, "type %s in Ignition, %s in PLC; kept" %
                                  (existing.get("typeId"), member["typeId"])))
    if missing:
        target = type_name + "/" + folder if folder else type_name
        plan.udt_extend.append((target, missing))
    for name in sorted(set(current_by_name) - desired_names):
        path = folder + "/" + name if folder else name
        plan.udt_stale.append((type_name, path))


def _group_of(tn, model, groups):
    """Folder for a variable of type name `tn`: the group of its UDT (or of an array's element UDT), else Other."""
    for _ in range(16):
        kind, val = _classify(tn, model)
        if kind == "array":
            tn = val[2]
            continue
        if kind == "udt":
            for rx, folder in groups:
                if rx.match(val):
                    return folder
        return DEFAULT_GROUP
    return DEFAULT_GROUP


def plan(data, tag_tree, types_tree, options=None):
    """Plan an import of `data` (XSY bytes) into one tag provider.

    tag_tree    children of the provider root (getConfiguration("[prov]", True)); paths are relative to it
    types_tree  children of _types_, the root of the provider's UDT folder (UDTs are written flat there)
    options     opcServer (required), prefix, groups, library,
                layouts (list of bytes: extra Control Expert exports / DDT files that define types)
    """
    opts = dict(DEFAULTS)
    opts.update(options or {})
    if not (opts["opcServer"] or "").strip():
        raise ImportRefused("OPC server name is required")
    prefix = (opts["prefix"] or "").strip()
    if not prefix:
        raise ImportRefused("OPC item prefix is required")
    server = opts["opcServer"].strip()
    groups = [(re.compile(rx), folder) for rx, folder in opts["groups"]]

    model = parse(data)
    _add_layouts(model, opts["layouts"])
    lib_diffs = _add_library(model, LIBRARY_TYPES if opts["library"] is None else opts["library"])
    types = _Types(model, prefix)
    existing_types = types_index(types_tree)
    # a provider-root browse can include the _types_ folder itself: it holds no tags
    recs = records([n for n in (tag_tree or []) if n.get("name") != "_types_"], "")
    inst, atoms, used = {}, {}, {}     # used: folder path -> {name: tagType} for the tags directly in that folder
    by_identity = {}
    for r in recs:
        if not r["top"]:
            continue
        used.setdefault(r["parent"], {})[r["name"]] = r["tagType"]
        if r["tagType"] == "UdtInstance":
            ident = _pval(r["params"].get(PARAM_TAG))
            if ident:
                inst.setdefault(ident, r)
                by_identity.setdefault(ident, []).append(r["path"])
        elif r["tagType"] == "AtomicTag" and r["opcItemPath"]:
            ident = _plc_key(r["opcItemPath"])
            if ident:
                atoms.setdefault(ident, r)
                by_identity.setdefault(ident, []).append(r["path"])

    p = Plan()
    p.variables_total = model.total
    p.variables_hmi = len(model.hmi)
    p.library = lib_diffs
    wanted = set()             # PLC identities the export still exposes
    new_docs = []              # (name, tagType, type, documentation) of tags this run creates

    def atomic_here(name, expr, dt, comment, folder):
        wanted.add(expr)
        rec = atoms.get(expr)
        if rec is None and expr in inst:
            p.conflicts.append((expr, "UDT instance %s in Ignition, %s in PLC; not changed"
                                % (inst[expr]["typeId"], dt)))
            return
        if rec:
            p.exists.append((expr, rec["path"]))
            if rec["dataType"] and rec["dataType"] != dt:
                p.conflicts.append((expr, "dataType %s in Ignition, %s in PLC; not changed"
                                    % (rec["dataType"], dt)))
            return
        if name in used.get(folder, {}):
            p.skipped.append((expr, "name already used under %s" % folder))
            return
        p.tag_create.append((folder, {
            "name": name, "tagType": "AtomicTag", "valueSource": "opc", "dataType": dt,
            "opcServer": server, "opcItemPath": prefix + expr, "documentation": comment}))
        new_docs.append((name, "AtomicTag", dt, comment))

    def instance_here(name, expr, type_name, comment, folder):
        wanted.add(expr)
        rec = inst.get(expr)
        if rec is None and expr in atoms:
            p.conflicts.append((expr, "atomic tag in Ignition, UDT %s in PLC; kept" % type_name))
            return
        if rec:
            p.exists.append((expr, rec["path"]))
            if _last(rec["typeId"]) != type_name:
                p.conflicts.append((expr, "type %s in Ignition, %s in PLC; not changed"
                                    % (rec["typeId"], type_name)))
            return
        if name in used.get(folder, {}):
            p.skipped.append((expr, "name already used under %s" % folder))
            return
        p.tag_create.append((folder, {
            "name": name, "tagType": "UdtInstance", "typeId": type_name,
            "parameters": {PARAM_PREFIX: {"dataType": "String", "value": prefix},
                           PARAM_SERVER: {"dataType": "String", "value": server},
                           PARAM_TAG: {"dataType": "String", "value": expr}},
            "documentation": comment}))
        new_docs.append((name, "UdtInstance", type_name, comment))

    def place(name, tn, comment, expr, folder):
        """Place one variable (any type, any nesting) under folder. expr is its PLC path, e.g. Station[1][2]."""
        kind, val = _classify(tn, model)
        if kind == "elem":
            atomic_here(name, expr, val, comment, folder)
        elif kind == "array":
            lo, hi, et = val
            ek, ev = _classify(et, model) if not _ARRAY_RE.match(et) else ("array", None)
            if ek == "elem":
                atomic_here(name, expr, ARRAY_OF[ev], comment, folder)
            else:
                if used.get(folder, {}).get(name, "Folder") != "Folder":
                    p.skipped.append((expr, "name already used under %s" % folder))
                    return
                for i in range(lo, hi + 1):
                    place("_%d" % i, et, comment, "%s[%d]" % (expr, i), "%s/%s" % (folder, name))
        else:
            instance_here(name, expr, val, comment, folder)

    for vname, tn, comment in model.hmi:
        wanted.add(vname)            # still exposed by the PLC, even when skipped below
        if not NAME_RE.match(vname or ""):
            p.skipped.append((vname, "name is not allowed in Ignition"))
            continue
        ok, why = types.buildable(tn)
        if not ok:
            p.skipped.append((vname, why))
            continue
        folder = _group_of(tn, model, groups)
        place(vname, tn, comment, vname, folder)

    # UDT definitions: create missing types, add missing members, report the rest.
    for tname in types.order:
        js = types.done[tname][0]
        if tname not in existing_types:
            p.udt_create.append(("", js))
            continue
        _plan_members(p, tname, "", existing_types[tname].get("tags") or [], js["tags"])

    for tname, (js, why) in types.done.items():
        if js is None:
            p.udt_skipped.append((tname, why))

    p.udt_create.sort(key=lambda item: types.order.index(item[1]["name"]))

    # Reports only: duplicates, tags the export no longer exposes, possible renames.
    for ident, paths in sorted(by_identity.items()):
        if len(paths) > 1:
            p.duplicates.append((ident, paths))
    for ident, rec in sorted(list(inst.items()) + list(atoms.items())):
        if ident not in wanted:
            p.not_in_plc.append((ident, rec["path"]))
    for ident, path in list(p.not_in_plc):
        rec = inst.get(ident) or atoms.get(ident)
        for name, ttype, dt, doc in new_docs:
            if doc and rec["documentation"] == doc and rec["tagType"] == ttype:
                p.renames.append((path, name))
                break
    return p


# ----------------------------------------------------------------------- report

def report_text(p, header):
    lines = list(header)
    if p.variables_addressed is None:
        lines.append("XSY variables: %d total, %d HMI-enabled, %d excluded by the HMI filter." %
                     (p.variables_total, p.variables_hmi, p.variables_total - p.variables_hmi))
    else:
        lines.append("XSY variables: %d total, %d with assigned addresses, %d without addresses." %
                     (p.variables_total, p.variables_addressed, p.variables_total - p.variables_addressed))

    def section(title, items, fmt):
        lines.append("")
        lines.append("%s (%d)" % (title, len(items)))
        for it in items:
            lines.append("  " + fmt(it))

    section("NEW UDT", p.udt_create,
            lambda it: "_types_/%s  (%d members)" % (it[1]["name"], len(it[1]["tags"])))
    section("EXTENDED UDT (new members added)", p.udt_extend,
            lambda it: "%s: + %s" % (it[0], ", ".join(t["name"] for t in it[1])))
    section("NEW TAG", p.tag_create, lambda it: "%s  (%s)" % (it[0] + "/" + it[1]["name"] if it[0] else it[1]["name"], it[1]["tagType"]))
    section("UP TO DATE", p.exists, lambda it: "%s -> %s" % (it[0], it[1]))
    section("DUPLICATE (reported, not changed)", p.duplicates, lambda it: "%s: %s" % (it[0], ", ".join(it[1])))
    section("NOT IN PLC (kept, not deleted)", p.not_in_plc, lambda it: "%s -> %s" % it)
    section("POSSIBLE RENAME (not changed)", p.renames, lambda it: "%s -> %s" % it)
    section("EFCLib v1 DIFFERS FROM EXPORT (EFCLib layout used)", p.library, lambda it: "%s: %s" % it)
    section("CONFLICT (reported, not changed)", p.conflicts, lambda it: "%s: %s" % it)
    section("UDT MEMBER NOT IN PLC (kept, not deleted)", p.udt_stale, lambda it: "%s.%s" % it)
    section("UDT MEMBER DIFFERENCE (reported, not changed)", p.udt_diff, lambda it: "%s.%s: %s" % it)
    section("SKIPPED TAG", p.skipped, lambda it: "%s: %s" % it)
    section("SKIPPED UDT", p.udt_skipped, lambda it: "%s: %s" % it)
    return "\n".join(lines)
