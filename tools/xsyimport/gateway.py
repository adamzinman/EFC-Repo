# -*- coding: utf-8 -*-
"""Gateway-side XSY importer for Perspective (Jython 2.7).

Install as the efc.xsyimport_gw project script. Run the dev checks in
docs/xsy-tag-import-strategy.md before enabling this view for a live provider.
"""
import hashlib
import json
from threading import RLock
from time import time
from uuid import uuid4
from xml.etree.ElementTree import ParseError

from efc import xsyimport as X


REQUIRED_ROLE = "Engineering"
MAX_UPLOAD_BYTES = 10 * 1000 * 1000
UPLOAD_TTL = 30 * 60

# Keep XSY bytes and the reviewed plan on the Gateway. A view only carries the
# upload token; it must match the authenticated session and the latest upload.
_pending = {}
_upload_lock = RLock()
_apply_lock = RLock()


def _session_id(session):
    if not session.props.auth.authenticated:
        raise X.ImportRefused("Sign in to use the importer.")
    return str(session.props.id)


def may_apply(session):
    auth = session.props.auth
    return bool(auth.authenticated and REQUIRED_ROLE in (auth.user.roles or []))


def upload(session, filename, data):
    session_id = _session_id(session)
    if not filename.lower().endswith(".xsy"):
        raise X.ImportRefused("Select a Control Expert .XSY export.")
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise X.ImportRefused("The XSY must be non-empty and at most 10 MB.")
    raw = "".join(chr(value & 0xFF) for value in data)  # Java byte[] -> Jython bytes
    token = uuid4().hex
    with _upload_lock:
        now = time()
        for key, item in list(_pending.items()):
            if item["expires"] <= now:
                del _pending[key]
        _pending[session_id] = {
            "token": token, "raw": raw, "expires": now + UPLOAD_TTL, "review": None,
        }
    return token


def _get_upload(session_id, token):
    pending = _pending.get(session_id)
    if not pending or pending["token"] != token or pending["expires"] <= time():
        raise X.ImportRefused("Upload the XSY again. The current upload is unavailable.")
    return pending


def _tree(path, root_name):
    """Accept the child list or a single enclosing provider/folder from getConfiguration."""
    config = system.tag.getConfiguration(path, True) or []
    if len(config) == 1:
        root = config[0]
        if (root.get("tagType") == "Provider" or
                (root.get("tagType") == "Folder" and root.get("name") == root_name)):
            return root.get("tags") or []
    return config


def _plan(raw, provider, opc_server, prefix):
    if not provider or any(char in provider for char in "[]/\\"):
        raise X.ImportRefused("Enter the tag provider name without path delimiters.")
    if opc_server not in system.opc.getServers():
        raise X.ImportRefused("Enter an OPC server name configured on this Gateway.")
    base = "[%s]" % provider
    providers = system.tag.browse("", {"tagType": "Provider"}).getResults()
    if not any(str(item["fullPath"]) == base or str(item["name"]) == provider for item in providers):
        raise X.ImportRefused("Tag provider %s was not found." % provider)

    tags = _tree(base, None)
    types = _tree(base + "_types_", "_types_")
    return X.plan(raw, tags, types, {"opcServer": opc_server, "prefix": prefix})


def _report(plan, settings):
    return X.report_text(plan, [
        "Tag provider: %s" % settings[0],
        "OPC server: %s" % settings[1],
        "OPC prefix: %s" % settings[2],
    ])


def _fingerprint(plan):
    actions = (plan.udt_create, plan.udt_extend, plan.tag_create)
    return hashlib.sha256(json.dumps(actions, sort_keys=True).encode("utf-8")).hexdigest()


def dry_run(session, token, provider, opc_server, prefix):
    session_id = _session_id(session)
    settings = (provider.strip(), opc_server.strip(), prefix.strip())
    with _upload_lock:
        pending = _get_upload(session_id, token)
        pending["review"] = None
    try:
        plan = _plan(pending["raw"], *settings)
    except ParseError as error:
        raise X.ImportRefused("The XSY contains invalid XML: %s" % error)
    with _upload_lock:
        _get_upload(session_id, token)["review"] = (settings, _fingerprint(plan))
    return {"report": _report(plan, settings), "canApply": may_apply(session) and not plan.is_noop()}


def _configure(parent, tags, errors):
    for result in system.tag.configure(parent, tags, "i"):
        if not result.isGood():
            errors.append("%s: %s" % (parent, result))


def _apply(plan, base):
    errors = []
    types_root = base + "_types_"
    for _, definition in plan.udt_create:
        _configure(types_root, [definition], errors)
        if errors:
            return errors
    for type_path, members in plan.udt_extend:
        _configure(types_root + "/" + type_path, members, errors)
        if errors:
            return errors

    folders = set()
    for folder, tag in plan.tag_create:
        parent = ""
        for name in folder.split("/"):
            if not name:
                continue
            path = parent + "/" + name if parent else name
            if path not in folders:
                _configure(base + parent, [{"name": name, "tagType": "Folder"}], errors)
                if errors:
                    return errors
                folders.add(path)
            parent = path
        _configure(base + folder, [tag], errors)
        if errors:
            return errors
    return errors


def apply(session, token, provider, opc_server, prefix):
    session_id = _session_id(session)
    settings = (provider.strip(), opc_server.strip(), prefix.strip())
    with _apply_lock:
        if not may_apply(session):
            raise X.ImportRefused("Applying changes requires the Engineering role.")
        with _upload_lock:
            pending = _get_upload(session_id, token)
            if not pending["review"] or pending["review"][0] != settings:
                raise X.ImportRefused("Run a dry run for the current settings before applying.")
            reviewed = pending["review"][1]
            pending["review"] = None
        plan = _plan(pending["raw"], *settings)
        if _fingerprint(plan) != reviewed:
            raise X.ImportRefused("The provider changed after the dry run. Review a fresh dry run.")
        with _upload_lock:
            _get_upload(session_id, token)
        errors = _apply(plan, "[%s]" % settings[0])
        remaining = _plan(pending["raw"], *settings)
        system.util.getLogger("XsyImport").info(
            "Provider %s applied by %s; %s errors; remaining %s" %
            (settings[0], session.props.auth.user.userName, len(errors), remaining.counts()))
        return _report(remaining, settings) + "\n\nApply errors (%d)\n%s" % (
            len(errors), "\n".join(errors))
