# -*- coding: utf-8 -*-
"""Generate the XSY import Perspective project (projects/XSYImport) for Ignition 8.1.

    python3 tools/xsyimport/build_view.py

The view calls efc.xsyimport_gw.handle(payload, auth) on the gateway. The planner and apply code
live in the gateway scripting project (see tools/xsyimport/README.md); this project only holds the view.

The generated project still needs a smoke test on an Ignition 8.1 development gateway.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..", "projects", "XSYImport")
VIEW_DIR = os.path.join(ROOT, "com.inductiveautomation.perspective", "views", "XSYImport", "Import")

# ---- event scripts (run on the gateway, per session) -------------------------------------

STARTUP = '''from efc import xsyimport_gw as g
self.view.custom.providers = [{"label": n, "value": n} for n in g.provider_names()]
self.view.custom.report = "Choose a provider and OPC server, upload the XSY, then click Dry run."
'''

INPUTS = '''from efc import xsyimport_gw as g
c = self.view.custom
payload = {"provider": c.provider, "opcServer": c.opcServer, "data": c.fileB64,
           "layouts": [data for data in c.layouts]}
'''

DRY_RUN = INPUTS + '''c.canApply = False
c.review = None
c.counts = ""
res = g.handle(payload, self.session.props.auth)
if "error" in res:
    c.report = res["error"]
else:
    c.report = res["report"]
    counts = res["counts"]
    c.counts = "%d new UDTs, %d UDTs to extend, %d new tags, %d documentation updates" % (
        counts["udt_create"], counts["udt_extend"], counts["tag_create"], counts["tag_update"])
    c.review = res["review"]
    c.canApply = res["canApply"]
'''

APPLY = INPUTS + '''if not c.canApply or not c.review:
    c.report = "Run a dry run first."
else:
    payload["review"] = c.review
    payload["dryRun"] = False
    c.canApply = False
    c.review = None
    res = g.handle(payload, self.session.props.auth)
    if "error" in res:
        c.report = res["error"]
    else:
        errors = res["errors"]
        pending = res["remaining"]
        summary = "Remaining: %d new UDTs, %d UDTs to extend, %d new tags, %d documentation updates." % (
            pending["udt_create"], pending["udt_extend"], pending["tag_create"], pending["tag_update"])
        status = "Import stopped: " + errors[0] if errors else "Import applied."
        c.report = status + "\\n" + summary + "\\n\\n" + res["report"]
'''

INVALIDATE = '''c = self.view.custom
c.canApply = False
c.review = None
c.counts = ""
c.report = "Run a dry run to review the current inputs."
'''

ON_FILE = INVALIDATE + '''from efc import xsyimport_gw as g
c.fileB64 = None
if event.file.name.lower().endswith(".xsy"):
    c.fileB64 = g.encode_file(event.file.getBytes())
else:
    c.report = "Choose an XSY variables export."
'''

ON_LAYOUT = INVALIDATE + '''from efc import xsyimport_gw as g
if event.file.name.lower().endswith((".xdd", ".xdb", ".xsy")):
    c.layouts = list(c.layouts) + [g.encode_file(event.file.getBytes())]
else:
    c.report = "Choose an XDD, XDB, or XSY layout file."
'''


def _script_event(code):
    return {"type": "script", "scope": "G",
            "config": {"script": "".join("\t" + line if line.strip() else line for line in code.splitlines(True))}}


def _label(name, text, style=None):
    return {"type": "ia.display.label", "version": 0, "meta": {"name": name},
            "props": {"text": text, "style": style or {}}}


def _button(name, text, script, enabled_expr=None):
    comp = {"type": "ia.input.button", "version": 0, "meta": {"name": name},
            "position": {"basis": "110px"},
            "props": {"text": text, "enabled": enabled_expr is None},
            "events": {"component": {"onActionPerformed": _script_event(script)}}}
    if enabled_expr:
        comp["propConfig"] = {"props.enabled": {"binding": {"type": "property", "config": {"path": enabled_expr}}}}
    return comp


def _upload(name, extensions, on_file, clear):
    return {"type": "ia.input.fileupload", "version": 0, "meta": {"name": name},
            "position": {"basis": "80px", "shrink": 0},
            "props": {"supportedFileTypes": extensions, "maxUploads": 1},
            "events": {"component": {
                "onFileReceived": _script_event(on_file),
                "onUploadsCleared": _script_event(INVALIDATE + clear + "\n")}}}


def build():
    view = {
        "custom": {"providers": [], "provider": None, "opcServer": "", "fileB64": None,
                   "report": "", "counts": "", "canApply": False, "review": None, "layouts": []},
        "params": {},
        "propConfig": {
            **{"custom." + name: {"onChange": {"script": _script_event(INVALIDATE.replace("self.view.custom", "self.custom"))["config"]["script"]}}
               for name in ("provider", "opcServer")},
            **{"custom." + name: {"access": "PRIVATE"}
               for name in ("fileB64", "review", "layouts")},
        },
        "props": {"defaultSize": {"width": 900, "height": 700}, "style": {"padding": "16px"}},
        "root": {
            "type": "ia.container.flex",
            "version": 0,
            "meta": {"name": "root"},
            "props": {"direction": "column", "gap": "10px"},
            "events": {"system": {"onStartup": _script_event(STARTUP)}},
            "children": [
                _label("Title", "XSY tag import", {"fontSize": "20px", "fontWeight": "bold"}),
                {"type": "ia.input.dropdown", "version": 0, "meta": {"name": "Provider"},
                 "props": {"placeholder": "Tag provider"},
                 "propConfig": {"props.options": {"binding": {"type": "property",
                                                              "config": {"path": "view.custom.providers"}}},
                                "props.value": {"binding": {"type": "property",
                                                            "config": {"path": "view.custom.provider", "bidirectional": True}}}}},
                {"type": "ia.input.text-field", "version": 0, "meta": {"name": "OPC"},
                 "props": {"placeholder": "OPC server name for this project"},
                 "propConfig": {"props.text": {"binding": {"type": "property",
                                                           "config": {"path": "view.custom.opcServer", "bidirectional": True}}}}},
                _label("XsyLabel", "Control Expert XSY export"),
                _upload("XsyFile", ["xsy"], ON_FILE, "c.fileB64 = None"),
                _label("LayoutsLabel", "Additional type layouts (optional)"),
                _upload("Layouts", ["xdd", "xdb", "xsy"], ON_LAYOUT, "c.layouts = []"),
                {"type": "ia.container.flex", "version": 0, "meta": {"name": "Actions"},
                 "props": {"direction": "row", "gap": "10px"},
                 "children": [
                     _button("DryRun", "Dry run", DRY_RUN),
                     _button("Apply", "Apply", APPLY, "view.custom.canApply")]},
                {"type": "ia.display.label", "version": 0, "meta": {"name": "Counts"},
                 "propConfig": {"props.text": {"binding": {"type": "property",
                                                           "config": {"path": "view.custom.counts"}}}},
                 "props": {"text": ""}},
                {"type": "ia.input.text-area", "version": 0, "meta": {"name": "Report"},
                 "position": {"basis": "220px", "grow": 1},
                 "props": {"readOnly": True, "style": {"fontFamily": "monospace"}},
                 "propConfig": {"props.text": {"binding": {"type": "property",
                                                           "config": {"path": "view.custom.report"}}}}},
            ],
        },
    }
    return view


def write():
    os.makedirs(VIEW_DIR, exist_ok=True)
    with open(os.path.join(VIEW_DIR, "view.json"), "w", encoding="utf-8") as f:
        json.dump(build(), f, indent=2)
        f.write("\n")
    with open(os.path.join(VIEW_DIR, "resource.json"), "w", encoding="utf-8") as f:
        json.dump({"scope": "G", "version": 1, "restricted": False, "overridable": True,
                   "files": ["view.json"],
                   "attributes": {"lastModification": {"actor": "efc-ignition-library",
                                                       "timestamp": "2026-10-22T00:00:00Z"}}}, f, indent=2)
        f.write("\n")
    with open(os.path.join(ROOT, "project.json"), "w", encoding="utf-8") as f:
        json.dump({"title": "XSYImport",
                   "description": "Import Control Expert XSY HMI variables into the project's tag provider. "
                                  "Needs the EFC_Tools gateway scripts (see tools/xsyimport/README.md).",
                   "parent": "EFC_Tools", "enabled": True, "inheritable": False}, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    write()
    print("wrote", os.path.relpath(VIEW_DIR, os.path.join(HERE, "..", "..")))
