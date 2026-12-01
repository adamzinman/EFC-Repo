#!/usr/bin/env python3
"""Convert a Control Expert XSY file to Ignition Tag Browser JSON offline.

Run with no arguments for the file-picker app, or pass the XSY path for CLI use.
"""
import argparse
import json
from pathlib import Path
import sys
from xml.etree.ElementTree import ParseError

import xsyimport as planner


def provider_export(plan):
    """Build the same provider-root structure as the RGTCR Designer export."""
    root = {"name": "", "tagType": "Provider", "tags": []}
    if plan.udt_create:
        root["tags"].append({
            "name": "_types_", "tagType": "Folder",
            "tags": [definition for _, definition in plan.udt_create],
        })

    folders = {"": root}
    for folder_path, tag in plan.tag_create:
        parent = root
        prefix = ""
        for name in folder_path.split("/") if folder_path else []:
            prefix = prefix + "/" + name
            if prefix not in folders:
                folders[prefix] = {"name": name, "tagType": "Folder", "tags": []}
                parent["tags"].append(folders[prefix])
            parent = folders[prefix]
        parent["tags"].append(tag)
    return root


def default_output(source):
    return source.with_name(source.stem + "_ignition_tags.json")


def report_path(output):
    return output.with_suffix(".report.txt")


def convert(source, output, opc_server, prefix=planner.DEFAULT_PREFIX, overwrite=False):
    """Write JSON and a conversion report and return the planner's counts."""
    report = report_path(output)
    if output.suffix.lower() != ".json":
        raise ValueError("The output filename must end in .json.")
    if source.resolve() in (output.resolve(), report.resolve()):
        raise ValueError("Choose a destination different from the source file.")
    if not overwrite:
        for path in (output, report):
            if path.exists():
                raise FileExistsError("Output already exists: %s" % path)

    plan = planner.plan(source.read_bytes(), [], [], {
        "opcServer": opc_server,
        "prefix": prefix,
    })
    payload = json.dumps(provider_export(plan), indent=2, ensure_ascii=False) + "\n"
    report_text = planner.report_text(plan, [
        "Source: %s" % source.name,
        "OPC server: %s" % opc_server.strip(),
        "OPC prefix: %s" % prefix.strip(),
        "Import at the target tag provider root with the Ignore collision policy.",
        "An existing UDT is ignored as a whole. Use the Gateway importer for additive updates.",
    ]) + "\n"
    output.write_text(payload, encoding="utf-8")
    report.write_text(report_text, encoding="utf-8")
    return plan.counts()


def summary(counts):
    return ("%d UDT definitions, %d tags and instances, %d HMI variables skipped, "
            "%d variables excluded by the HMI filter." %
            (counts["udt_create"], counts["tag_create"], counts["skipped"],
             counts["variables_excluded"]))


def run_gui():
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        root = tk.Tk()
    except (ImportError, RuntimeError) as error:
        print("Cannot open the file-picker app: %s. Pass an XSY path to use the CLI." % error,
              file=sys.stderr)
        return 1
    except tk.TclError as error:
        print("Cannot open the file-picker app: %s. Pass an XSY path to use the CLI." % error,
              file=sys.stderr)
        return 1

    root.title("XSY to Ignition JSON")
    root.columnconfigure(1, weight=1)
    source = tk.StringVar()
    server = tk.StringVar()
    prefix = tk.StringVar(value=planner.DEFAULT_PREFIX)
    status = tk.StringVar()

    def pick_source():
        path = filedialog.askopenfilename(parent=root, filetypes=[
            ("Control Expert variables", "*.xsy *.XSY"), ("All files", "*")])
        if path:
            source.set(path)

    def run_conversion():
        if not source.get().strip() or not server.get().strip() or not prefix.get().strip():
            messagebox.showerror(root.title(), "Select an XSY and enter the OPC server and prefix.",
                                 parent=root)
            return
        input_path = Path(source.get())
        path = filedialog.asksaveasfilename(
            parent=root, initialdir=input_path.parent, initialfile=default_output(input_path).name,
            defaultextension=".json", filetypes=[("Ignition tag JSON", "*.json")],
            confirmoverwrite=False)
        if not path:
            return
        output = Path(path)
        overwrite = output.exists() or report_path(output).exists()
        if overwrite and not messagebox.askyesno(
                root.title(), "Replace the existing JSON or report at this destination?", parent=root):
            return
        try:
            counts = convert(input_path, output, server.get(), prefix.get(), overwrite)
        except (OSError, ValueError, ParseError, planner.ImportRefused) as error:
            status.set("")
            messagebox.showerror(root.title(), str(error), parent=root)
            return
        status.set(summary(counts))

    fields = [("Control Expert XSY", source), ("Ignition OPC server name", server),
              ("OPC item prefix", prefix)]
    for row, (label, variable) in enumerate(fields):
        ttk.Label(root, text=label).grid(row=row, column=0, padx=12, pady=8, sticky="w")
        ttk.Entry(root, textvariable=variable, width=48).grid(
            row=row, column=1, padx=12, pady=8, sticky="ew")
    ttk.Button(root, text="Browse…", command=pick_source).grid(row=0, column=2, padx=12)
    ttk.Button(root, text="Save Ignition JSON…", command=run_conversion).grid(
        row=3, column=1, padx=12, pady=8, sticky="w")
    ttk.Label(root, textvariable=status, wraplength=520).grid(
        row=4, column=0, columnspan=3, padx=12, pady=8, sticky="w")
    root.mainloop()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xsy", type=Path, nargs="?", help="Control Expert XSY export")
    parser.add_argument("-o", "--output", type=Path, help="destination tag JSON")
    parser.add_argument("--opc-server", help="exact OPC connection name configured in Ignition")
    parser.add_argument("--opc-prefix", default=planner.DEFAULT_PREFIX,
                        help="OPC item prefix (default: %(default)s)")
    parser.add_argument("--force", action="store_true", help="replace existing output files")
    args = parser.parse_args(argv)
    if args.xsy is None:
        if args.output or args.opc_server or args.force or args.opc_prefix != planner.DEFAULT_PREFIX:
            parser.error("pass an XSY path when using command-line options")
        return run_gui()

    server = args.opc_server
    output = args.output or default_output(args.xsy)
    try:
        if server is None:
            server = input("Ignition OPC server name: ")
        counts = convert(args.xsy, output, server, args.opc_prefix, args.force)
    except (OSError, ValueError, ParseError, planner.ImportRefused, EOFError) as error:
        parser.exit(1, "Conversion failed: %s\n" % error)
    print(summary(counts))
    print(output)
    print(report_path(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
