# -*- coding: utf-8 -*-
"""XSY tag import: Designer and gateway glue (Jython 2.7, Ignition 8.1).

UNTESTED ON A GATEWAY. Every line marked VERIFY is an API or behaviour to confirm
on the dev gateway before the first real import. The planning logic in
xsyimport.py is tested offline (test_xsyimport.py).

Install (gateway scripting project, inheritable library):
  Project Library  efc/xsyimport.py      <- copy of tools/xsyimport/xsyimport.py
  Project Library  efc/library_types.py  <- copy of tools/xsyimport/library_types.py (run build_library.py first)
  Project Library  efc/xsyimport_gw.py   <- this file
  Message handler  name "xsyImport"      -> calls efc.xsyimport_gw.handleDesigner(payload), restricted to Engineering

Run from the Designer Script Console:
  from efc import xsyimport_gw
  xsyimport_gw.designerRun()

Flow: ask tag provider + OPC server, pick the .XSY, dry run on the gateway, save the report
next to the file, confirm, apply, re-read and report what is left.
"""
import base64
import binascii
import datetime
import hashlib
import json
import threading

from efc import xsyimport as X

PROJECT = "EFC_Tools"
HANDLER = "xsyImport"
REQUIRED_ROLE = "Engineering"

log = system.util.getLogger("XsyImport")
_apply_lock = threading.RLock()


def provider_names():
    """List tag provider roots using the same browse API in both entry points."""
    paths = [str(row["fullPath"]) for row in system.tag.browse("").getResults()]
    return sorted(path[1:-1] for path in paths
                  if path.startswith("[") and path.endswith("]") and path != "[]")


def _tree(path):
    """Read the configurations of the immediate children, including their descendants."""
    nodes = []
    for row in system.tag.browse(path).getResults():
        nodes.extend(system.tag.getConfiguration(str(row["fullPath"]), True))
    return nodes


def encode_file(raw):
    return base64.b64encode(bytearray(b & 0xff for b in raw)).decode("ascii")


def _decode(data):
    try:
        return base64.b64decode(data)
    except (TypeError, ValueError, binascii.Error):
        raise X.ImportRefused("The uploaded file could not be decoded. Upload it again.")


def _plan(payload):
    provider = payload.get("provider")
    if not provider or provider not in provider_names():
        raise X.ImportRefused("Select an available tag provider.")
    if not payload.get("data"):
        raise X.ImportRefused("Upload a Control Expert XSY file.")
    root = "[" + provider + "]"
    opts = {"opcServer": payload.get("opcServer"),
            "prefix": payload.get("prefix") or X.DEFAULT_PREFIX,
            "syncDocumentation": payload.get("syncDocumentation", True),
            "layouts": [_decode(x) for x in payload.get("layouts") or []]}
    p = X.plan(_decode(payload["data"]), _tree(root), _tree(root + "_types_"), opts)
    header = ["XSY tag import, provider %s, OPC server %s" % (root, opts["opcServer"]),
              "UDTs flat in %s_types_, tags grouped by UDT under the provider root" % root,
              "Planner version %s" % X.VERSION, ""]
    return p, X.report_text(p, header), root


class ApplyError(Exception):
    pass


def _configure(parent, entries, policy):
    try:
        results = list(system.tag.configure(parent, entries, policy))
    except Exception as e:
        raise ApplyError("%s: %s" % (parent, e))
    if len(results) != len(entries):
        raise ApplyError("%s: received %d results for %d entries" % (parent, len(results), len(entries)))
    for entry, quality in zip(entries, results):
        if not quality.isGood():
            raise ApplyError("%s / %s: %s" % (parent, entry["name"], quality))


def _apply(p, root):
    """Apply types before instances and stop when a write fails."""
    types_root = root + "_types_"
    try:
        for _, js in p.udt_create:
            _configure(types_root, [js], "a")
        for tname, members in p.udt_extend:
            _configure(types_root, [{"name": tname, "tagType": "UdtType", "tags": members}], "m")
        ready = {""}
        for folder, js in p.tag_create:
            parent = ""
            for name in folder.split("/") if folder else ():
                path = parent + "/" + name if parent else name
                if path not in ready:
                    _configure(root + parent, [{"name": name, "tagType": "Folder"}], "i")
                    ready.add(path)
                parent = path
            _configure(root + folder, [js], "a")
        for path, props in p.tag_update:
            parent, _, name = path.rpartition("/")
            if not system.tag.exists(root + path):
                raise ApplyError("%s: tag disappeared after planning" % (root + path))
            entry = dict(props, name=name)
            _configure(root + parent, [entry], "m")
    except ApplyError as e:
        return [str(e)]
    return []


def _review_id(payload, p, root):
    reviewed = [root, payload, p.udt_create, p.udt_extend, p.tag_create, p.tag_update]
    return hashlib.sha256(json.dumps(reviewed, sort_keys=True).encode("utf-8")).hexdigest()


def _run(payload, may_apply, user):
    dry = payload.get("dryRun", True)
    if not dry and not may_apply:
        return {"error": "Applying requires the %s role." % REQUIRED_ROLE}
    inputs = dict((key, payload[key]) for key in
                  ("provider", "opcServer", "data", "layouts", "prefix", "syncDocumentation") if key in payload)
    try:
        with _apply_lock:
            p, report, root = _plan(inputs)
            review = _review_id(inputs, p, root)
            if dry:
                return {"report": report, "counts": p.counts(), "review": review,
                        "canApply": may_apply and not p.is_noop()}
            if payload.get("review") != review:
                return {"error": "The inputs or pending changes have changed. Run a new dry run."}
            bad = _apply(p, root)
            remaining, _, _ = _plan(inputs)
    except X.ImportRefused as e:
        return {"error": str(e)}
    log.info("XSY import provider %s by %s: %s; errors %d"
             % (root, user, p.counts(), len(bad)))
    return {"report": report, "counts": p.counts(), "errors": bad, "remaining": remaining.counts()}


def handle(payload, auth):
    """Perspective entry point. Pass the current session's built-in auth properties."""
    if not auth.authenticated:
        return {"error": "Sign in to run the XSY import."}
    return _run(payload, REQUIRED_ROLE in (auth.user.roles or []), auth.user.userName)


def handleDesigner(payload):
    """Entry point for the Gateway Message Handler restricted to the Engineering role."""
    return _run(payload, True, "Engineering Designer session")


# ------------------------------------------------------------------- Designer side

def designerRun():
    names = provider_names()
    if not names:
        system.gui.messageBox("No tag providers found.")
        return
    provider = (system.gui.inputBox("Tag provider for this project. Available: %s" % ", ".join(names), "")
                or "").strip().strip("[]")
    if not provider:
        return
    if provider not in names:
        system.gui.messageBox("'%s' is not a tag provider. Available: %s" % (provider, ", ".join(names)))
        return
    opc = (system.gui.inputBox("OPC server name for this project, as used by the UDT OPC Server parameter:", "")
           or "").strip()
    if not opc:
        return
    path = system.file.openFile("xsy")   # VERIFY: extension filter syntax in the 8.1 Designer
    if not path:
        return
    data = encode_file(system.file.readFileAsBytes(path))
    layouts = []
    while system.gui.confirm("Add a layout file for types the export does not define?\n"
                             "(EFCLib v1 types are built in and never need one.)"):
        lp = system.file.openFile("")   # VERIFY: no filter = any file type
        if not lp:
            break
        layouts.append(encode_file(system.file.readFileAsBytes(lp)))
    payload = {"provider": provider, "opcServer": opc, "data": data, "dryRun": True,
               "layouts": layouts}

    res = system.util.sendRequest(PROJECT, HANDLER, payload)   # VERIFY: 8.1 sendRequest signature
    if "error" in res:
        system.gui.messageBox(res["error"])
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    reportPath = "%s_%s_%s_report.txt" % (path.rsplit(".", 1)[0], provider, stamp)
    system.file.writeFile(reportPath, res["report"])
    print(res["report"])
    print("Report saved to %s" % reportPath)
    c = res["counts"]
    summary = ("Create %d UDT, extend %d UDT, create %d tags, update %d docs.\n"
               "Conflicts (not changed): %d. Skipped: %d tags, %d UDTs.\n\nApply now?") % (
        c["udt_create"], c["udt_extend"], c["tag_create"], c["tag_update"],
        c["conflicts"], c["skipped"], c["udt_skipped"])
    if not res["canApply"] or not system.gui.confirm(summary):
        return

    payload["review"] = res["review"]
    payload["dryRun"] = False
    res = system.util.sendRequest(PROJECT, HANDLER, payload)
    if "error" in res:
        system.gui.messageBox(res["error"])
        return
    errs = res.get("errors", [])
    msg = "Applied. Errors: %d. Still to create after re-read: %s" % (len(errs), res.get("remaining"))
    if errs:
        msg += "\n" + "\n".join(errs[:20])
    system.gui.messageBox(msg)
