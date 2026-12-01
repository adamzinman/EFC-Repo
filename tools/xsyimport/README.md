# Control Expert XSY to Ignition tags

## Standalone converter

Use Python 3.8 or newer. Keep `xsy_to_ignition_json.py`, `xsyimport.py`, and `library_types.py`
in the same directory. The converter uses the Python standard library and runs offline.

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
