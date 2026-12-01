# Control Expert XSY to Ignition tags

## Standalone converter

Use Python 3.8 or newer. Keep the converter and its Python modules together in this directory. The converter uses the Python standard library and runs offline.

From the repository root, launch the file-picker app:

```text
python tools/xsyimport/xsy_to_ignition_json.py
```

On Windows, `py -3` can also launch it. The file-picker app uses Tkinter. The CLI works on
Python installations without Tkinter:

```text
python tools/xsyimport/xsy_to_ignition_json.py RGTCR_variables.XSY --opc-server "Your Ignition OPC connection"
```

Enter the **exact OPC connection name from Ignition**. Set the item prefix to match a browsed
tag on that connection. The default is `ns=2;s=0:`. To select a different prefix from the CLI,
use `--opc-prefix "…"`. Use `--output` to choose the JSON destination.

The converter writes a provider-root tag JSON file and a `.report.txt` file alongside it.
In the Ignition Designer Tag Browser, select the target provider root and use **Import Tags →
Direct → Ignore**. Try it in the disposable dev provider first. An existing UDT definition is
ignored under this collision policy. Use the Gateway workflow for additive member updates.

For the RGTCR sample, the converter produces 21 UDT definitions and 222 tags or instances.
It reports seven x80 card variables, six DFB variables, and 279 variables excluded by the HMI filter.
The JSON shape was compared with the checked-in Designer export. The actual Designer import is
pending on the dev Gateway.

### Modbus import

Select **Modbus** in the standalone app. Enter the Ignition OPC server, the configured
Ignition Modbus device name, the optional unit ID, and the Ignition item number that
corresponds to PLC offset zero. The default item number is 1, so `%MW0` as an INT becomes
`[Device]HR1`. Choose 0 if the configured connection uses `[Device]HR0` for that address.

```text
python tools/xsyimport/xsy_to_ignition_json.py input.XSY --method modbus --opc-server "Ignition OPC UA Server" --modbus-device M580 --unit-id 1
```

The converter writes tag JSON, the text report, and a filterable `.modbus-map.xlsx` workbook.
The workbook shows the XSY address, PLC offset or range, exact OPC item path, mapping status,
and review notes. It lists all addressed variables, including those the converter skips.
An overlap is flagged for each affected tag in the workbook. Check these addresses and the
device word order against known PLC values before using the generated tags.

Modbus mode selects variables with an assigned address regardless of the HMI checkbox.
It supports `%M` coils, `%MW` holding registers and explicit register bits, and `%MD`/`%MF`
double-word locations for the supported scalar types. It expands one-dimensional arrays
into indexed tags or UDT instances.

Standard located M580 DDTs produce `<DDTName>_MB` definitions and instances. The converter
reads member declarations in XSY order, applies the M580 byte, word and double-word
alignment rules, and binds each member to the instance's `BaseAddress` plus its word offset.
A BOOL in either byte of a word uses bit 0 or bit 8. Nested members appear in folders within
the parent UDT to preserve their byte position. The Excel map shows each calculated byte
offset and resolved member address.

DDTs that contain strings are listed as skipped until their storage and padding are verified.
Unsupported scalar types and address combinations are listed with skip reasons. Variables
without an address are counted in the report. Check a pair of BOOL members and a known REAL
on a development M580. Verify the device's word order and mask-write support before using
bit writes. See Schneider's [Control Expert reference manual](https://www.se.com/us/en/download/document/35006144K01000/)
and the [Ignition Modbus addressing guide](https://docs.inductiveautomation.com/docs/8.1/ignition-modules/opc-ua/opc-ua-drivers/modbus/modbus-addressing).

## Perspective workflow

Use the Perspective project in `projects/XSYImport`. Zip the folder contents with `project.json`
at the root and import it into your dev Gateway. In the project's Designer Project Library,
install the following Python scripts:

| Script module | Source |
|---|---|
| `efc.xsyimport` | `xsyimport.py` |
| `efc.library_types` | `library_types.py` |
| `efc.xsyimport_gw` | `gateway.py` |

Assign the `XSYImport/Import` view to a page in Designer. Configure project access through
your Identity Provider and confirm its Engineering role mapping. An authenticated user can run
a dry run. Apply also checks the authenticated user's Engineering role on the Gateway.

Enter the provider, OPC server and prefix, upload the XSY, and run a dry run. Review the report
before choosing Apply. After Apply, the report shows remaining actions and any errors.

The generated view needs validation on the exact 8.1 and 8.3 builds. To regenerate it:

```text
python tools/xsyimport/build_view.py
```

## Offline tests

```text
python tools/xsyimport/test_xsyimport.py
```

See the [import strategy and dev Gateway test plan](../../docs/xsy-tag-import-strategy.md).
