#!/usr/bin/env python3
"""Convert a Control Expert XSY file to Ignition Tag Browser JSON offline.

Run with no arguments for the file-picker app, or pass the XSY path for CLI use.
"""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError

import modbus
import modbus_workbook
import xsyimport as planner


VERSION = "1.3.0"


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


def map_path(output):
    return output.with_suffix(".modbus-map.xlsx")


def convert(source, output, opc_server, prefix=planner.DEFAULT_PREFIX, overwrite=False,
            *, method="opc", device="", unit_id=None, first_address=1):
    """Write Ignition JSON and its review files. Return the planner counts."""
    report = report_path(output)
    workbook = map_path(output)
    outputs = (output, report, workbook) if method == "modbus" else (output, report)
    if output.suffix.lower() != ".json":
        raise ValueError("The output filename must end in .json.")
    for path in outputs:
        if source.resolve() == path.resolve() or path.is_dir():
            raise ValueError("Choose a destination file different from the source.")
        if not overwrite and path.exists():
            raise FileExistsError("Output already exists: %s" % path)

    raw = source.read_bytes()
    if method == "modbus":
        plan, points = modbus.plan(raw, opc_server, device, unit_id, first_address)
        settings = [
            ("XSY source", source.name),
            ("Converter version", VERSION),
            ("OPC server", opc_server.strip()),
            ("Ignition Modbus device", device.strip()),
            ("Unit ID", unit_id if unit_id is not None else "Driver default"),
            ("Ignition address for PLC offset 0", first_address),
            ("Variable selection", "All variables with an assigned address"),
            ("DDT layout", "Modicon M580 standard DDTs, Schneider 35006144"),
            ("Addressed XSY variables", plan.variables_addressed),
            ("Unaddressed XSY variables", plan.variables_total - plan.variables_addressed),
            ("Review", "Verify address base and word order on the configured device."),
        ]
    elif method == "opc":
        plan = planner.plan(raw, [], [], {"opcServer": opc_server, "prefix": prefix})
        settings = [("Source", source.name), ("OPC server", opc_server.strip()),
                    ("OPC prefix", prefix.strip())]
    else:
        raise ValueError("Select OPC or Modbus.")
    payload = json.dumps(provider_export(plan), indent=2, ensure_ascii=False) + "\n"
    report_text = planner.report_text(plan, [
        "%s: %s" % (key, value) for key, value in settings
    ] + [
        "Import at the target tag provider root with the Ignore collision policy.",
        ("Review the accompanying Modbus map before use." if method == "modbus" else
         "An existing UDT is ignored as a whole. Use the Gateway importer for additive updates."),
    ]) + "\n"
    # Build every output successfully before replacing any existing destination.
    with TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory)
        (temporary / output.name).write_text(payload, encoding="utf-8")
        (temporary / report.name).write_text(report_text, encoding="utf-8")
        if method == "modbus":
            modbus_workbook.write(temporary / workbook.name, settings, points)
        for path in outputs:
            (temporary / path.name).replace(path)
    return plan.counts()


def summary(counts):
    if "variables_addressed" in counts:
        return ("%d Modbus UDT definitions, %d tags and instances, "
                "%d addressed variables skipped, %d variables without an address." %
                (counts["udt_create"], counts["tag_create"], counts["skipped"],
                 counts["variables_excluded"]))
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

    root.title("XSY to Ignition JSON " + VERSION)
    root.columnconfigure(1, weight=1)
    source = tk.StringVar()
    server = tk.StringVar()
    prefix = tk.StringVar(value=planner.DEFAULT_PREFIX)
    status = tk.StringVar()
    method = tk.StringVar(value="OPC")
    device = tk.StringVar()
    unit_id = tk.StringVar()
    first_address = tk.StringVar(value="1")

    def pick_source():
        path = filedialog.askopenfilename(parent=root, filetypes=[
            ("Control Expert variables", "*.xsy *.XSY"), ("All files", "*")])
        if path:
            source.set(path)

    def run_conversion():
        selected = method.get().lower()
        if not source.get().strip() or not server.get().strip():
            messagebox.showerror(root.title(), "Select an XSY and enter the Ignition OPC server name.",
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
        outputs = [output, report_path(output)]
        if selected == "modbus":
            outputs.append(map_path(output))
        overwrite = any(path.exists() for path in outputs)
        if overwrite and not messagebox.askyesno(
                root.title(), "Replace the existing conversion files at this destination?", parent=root):
            return
        try:
            unit = int(unit_id.get()) if selected == "modbus" and unit_id.get().strip() else None
            counts = convert(input_path, output, server.get(), prefix.get(), overwrite,
                             method=selected, device=device.get(), unit_id=unit,
                             first_address=int(first_address.get()))
        except (OSError, ValueError, ParseError, planner.ImportRefused) as error:
            status.set("")
            messagebox.showerror(root.title(), str(error), parent=root)
            return
        status.set(summary(counts))

    fields = [("Control Expert XSY", source), ("Ignition OPC server name", server)]
    for row, (label, variable) in enumerate(fields):
        ttk.Label(root, text=label).grid(row=row, column=0, padx=12, pady=8, sticky="w")
        ttk.Entry(root, textvariable=variable, width=48).grid(
            row=row, column=1, padx=12, pady=8, sticky="ew")
    ttk.Button(root, text="Browse…", command=pick_source).grid(row=0, column=2, padx=12)
    ttk.Label(root, text="Import method").grid(row=2, column=0, padx=12, sticky="w")
    selector = ttk.Combobox(root, textvariable=method, values=("OPC", "Modbus"), state="readonly")
    selector.grid(row=2, column=1, padx=12, pady=8, sticky="ew")

    options = ttk.Frame(root)
    options.grid(row=3, column=0, columnspan=3, padx=12, sticky="ew")
    options.columnconfigure(1, weight=1)
    opc_label = ttk.Label(options, text="OPC item prefix")
    opc_field = ttk.Entry(options, textvariable=prefix)
    opc_label.grid(row=0, column=0, padx=(0, 12), pady=4, sticky="w")
    opc_field.grid(row=0, column=1, pady=4, sticky="ew")
    modbus_fields = []
    for row, (label, variable) in enumerate([
        ("Ignition Modbus device", device), ("Unit ID (optional)", unit_id),
        ("Ignition address for PLC offset 0", first_address),
    ], 1):
        text = ttk.Label(options, text=label)
        entry = (ttk.Combobox(options, textvariable=variable, values=("1", "0"), state="readonly")
                 if variable is first_address else ttk.Entry(options, textvariable=variable))
        text.grid(row=row, column=0, padx=(0, 12), pady=4, sticky="w")
        entry.grid(row=row, column=1, pady=4, sticky="ew")
        modbus_fields.extend((text, entry))

    def show_options(event=None):
        for widgets, show in (
            ((opc_label, opc_field), method.get() == "OPC"),
            (modbus_fields, method.get() == "Modbus"),
        ):
            for widget in widgets:
                (widget.grid if show else widget.grid_remove)()

    selector.bind("<<ComboboxSelected>>", show_options)
    show_options()
    ttk.Button(root, text="Save Ignition JSON…", command=run_conversion).grid(
        row=4, column=1, padx=12, pady=8, sticky="w")
    ttk.Label(root, textvariable=status, wraplength=520).grid(
        row=5, column=0, columnspan=3, padx=12, pady=8, sticky="w")
    root.mainloop()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="XSY to Ignition JSON " + VERSION)
    parser.add_argument("xsy", type=Path, nargs="?", help="Control Expert XSY export")
    parser.add_argument("-o", "--output", type=Path, help="destination tag JSON")
    parser.add_argument("--opc-server", help="exact OPC connection name configured in Ignition")
    parser.add_argument("--opc-prefix", default=planner.DEFAULT_PREFIX,
                        help="OPC item prefix (default: %(default)s)")
    parser.add_argument("--method", choices=("opc", "modbus"), default="opc")
    parser.add_argument("--modbus-device", default="", help="Ignition Modbus device name")
    parser.add_argument("--unit-id", type=int, help="Modbus unit ID (omit to use driver default)")
    parser.add_argument("--first-address", type=int, choices=(0, 1), default=1,
                        help="Ignition address corresponding to PLC offset 0 (default: 1)")
    parser.add_argument("--force", action="store_true", help="replace existing output files")
    args = parser.parse_args(argv)
    if args.xsy is None:
        if (args.output or args.opc_server or args.force or args.opc_prefix != planner.DEFAULT_PREFIX
                or args.method != "opc" or args.modbus_device or args.unit_id is not None
                or args.first_address != 1):
            parser.error("pass an XSY path when using command-line options")
        return run_gui()

    server = args.opc_server
    output = args.output or default_output(args.xsy)
    try:
        if server is None:
            server = input("Ignition OPC server name: ")
        counts = convert(args.xsy, output, server, args.opc_prefix, args.force, method=args.method,
                         device=args.modbus_device, unit_id=args.unit_id,
                         first_address=args.first_address)
    except (OSError, ValueError, ParseError, planner.ImportRefused, EOFError) as error:
        parser.exit(1, "Conversion failed: %s\n" % error)
    print(summary(counts))
    print(output)
    print(report_path(output))
    if args.method == "modbus":
        print(map_path(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
