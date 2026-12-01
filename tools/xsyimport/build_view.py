# -*- coding: utf-8 -*-
"""Generate the XSY import Perspective view. Run with CPython 3."""
import json
from pathlib import Path
from textwrap import indent

from xsyimport import DEFAULT_PREFIX

ROOT = Path(__file__).resolve().parents[2] / "projects" / "XSYImport"
VIEW = ROOT / "com.inductiveautomation.perspective" / "views" / "XSYImport" / "Import"

UPLOAD = """c.canApply = False
c.uploadToken = None
c.filename = ""
c.uploadToken = g.upload(self.session, event.file.name, event.file.getBytes())
c.filename = event.file.name
c.report = "File received. Run a dry run to review the changes."
"""

DRY_RUN = """c.canApply = False
result = g.dry_run(self.session, c.uploadToken, c.provider, c.opcServer, c.prefix)
c.report = result["report"]
c.canApply = result["canApply"]
"""

APPLY = """c.canApply = False
c.report = g.apply(self.session, c.uploadToken, c.provider, c.opcServer, c.prefix)
"""


def event(name, code):
    script = ("from efc import xsyimport_gw as g\n"
              "from efc.xsyimport import ImportRefused\n"
              "c = self.view.custom\n"
              "try:\n" + indent(code, "    ") +
              "except ImportRefused as error:\n"
              "    c.report = str(error)\n"
              "except Exception as error:\n"
              "    system.util.getLogger('XsyImport').error(str(error))\n"
              "    c.report = 'Importer error. Check the Gateway logs and run a fresh dry run.'")
    return {"component": {name: {
        "type": "script", "scope": "G", "config": {"script": indent(script, "\t")},
    }}}


def component(type_name, name, props, **extra):
    return {"type": type_name, "version": 0, "meta": {"name": name}, "props": props, **extra}


def bind(prop, name, bidirectional=False):
    config = {"path": "view.custom." + name}
    if bidirectional:
        config["bidirectional"] = True
    return {prop: {"binding": {"type": "property", "config": config}}}


def field(name, label):
    return component("ia.input.text-field", name, {"placeholder": label},
                     propConfig=bind("props.text", name, bidirectional=True))


def build():
    return {
        "custom": {
            "provider": "", "opcServer": "", "prefix": DEFAULT_PREFIX, "filename": "",
            "report": "", "canApply": False, "uploadToken": None,
        },
        "params": {},
        "props": {"defaultSize": {"width": 900, "height": 700}},
        "root": component("ia.container.flex", "root", {
            "direction": "column", "style": {"padding": "16px", "gap": "10px"},
        }, children=[
            field("provider", "Tag provider name"),
            field("opcServer", "OPC server name"),
            field("prefix", "OPC item prefix"),
            component("ia.input.file-upload", "XsyFile", {
                "supportedFileTypes": ["xsy", "XSY"], "fileSizeLimit": 10, "maxUploads": 1,
            }, events=event("onFileReceived", UPLOAD)),
            component("ia.display.label", "Filename", {},
                      propConfig=bind("props.text", "filename")),
            component("ia.container.flex", "Actions", {
                "direction": "row", "style": {"gap": "10px"},
            }, children=[
                component("ia.input.button", "DryRun", {"text": "Dry run"},
                          events=event("onActionPerformed", DRY_RUN)),
                component("ia.input.button", "Apply", {"text": "Apply", "enabled": False},
                          propConfig=bind("props.enabled", "canApply"),
                          events=event("onActionPerformed", APPLY)),
            ]),
            component("ia.input.text-area", "Report", {
                "readOnly": True, "style": {"fontFamily": "monospace"},
            }, position={"grow": 1, "basis": "240px"}, propConfig=bind("props.text", "report")),
        ]),
    }


if __name__ == "__main__":
    VIEW.mkdir(parents=True, exist_ok=True)
    (VIEW / "view.json").write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print("wrote", VIEW.relative_to(ROOT.parent.parent))
