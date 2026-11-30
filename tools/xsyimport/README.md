# XSY tag import (Control Expert V16.2 -> Ignition 8.1)

Imports the variables that have **HMI Variable** ticked in Control Expert into the project's own tag
provider (one provider per project, no line folder). Design and rules: [`docs/xsy-tag-import-strategy.md`](../../docs/xsy-tag-import-strategy.md).

| File | What it is | Tested |
|---|---|---|
| `xsyimport.py` | Pure planner: parse the XSY, decide what to create/extend/update/skip. No `system.*` calls. Runs in Jython 2.7 and CPython. | offline, `test_xsyimport.py` |
| `gateway.py` | Designer and Perspective entry points, dry run, apply and re-read. Jython 2.7. | mocked offline |
| `test_xsyimport.py` | Tests against `samples/xsy-import/` (the 2026 RGTCR export and its tag export). | run it |

## Export from Control Expert Classic

In the Project Browser, select **Variables & FB instances** and export the variables to **XSY**.
Include DDT and DFB type content. The variables you want in Ignition must have **HMI Variable** set.
If a referenced type is absent from the export and EFCLib v1, include its XDD, XDB, or XSY layout with the import.

## Install on the development gateway

1. Create or use an inheritable Ignition project named `EFC_Tools`. In its Project Library, install
   `xsyimport.py`, `library_types.py`, and `gateway.py` as `efc.xsyimport`, `efc.library_types`,
   and `efc.xsyimport_gw`, respectively.
2. Run `python3 build.py --dist` from the repository root. Import `dist/XSYImport_PROJECT.zip` into
   the gateway. The project inherits the scripts from `EFC_Tools`.
3. In the Designer's Perspective Page Configuration, map a page such as `/` to `XSYImport/Import`.
   Set the project's Identity Provider so its users receive the `Engineering` role for applying imports.
4. For the optional Designer console entry point, add a Gateway Message Handler called `xsyImport` in
   `EFC_Tools`. In its Security settings, restrict requests to `Engineering`, then use
   `return efc.xsyimport_gw.handleDesigner(payload)` as its body. Run
   `from efc import xsyimport_gw; xsyimport_gw.designerRun()` in the Designer Script Console.

## Run in Perspective

1. Sign in, select the destination tag provider, and enter the OPC server name used by that project.
2. Upload the XSY and any supplemental layouts needed to resolve missing types.
3. Click **Dry run**. Review the UDT definitions, additions to existing UDTs, new tags, documentation
   updates, and skipped or conflicting items.
4. An `Engineering` user can click **Apply**. If the pending writes changed since the review, run a
   fresh dry run. The gateway creates definitions before their instances and checks what remains after applying.

The Perspective view and tag configuration calls still need a smoke test on an Ignition 8.1 development gateway.
Try the sample against a disposable tag provider, verify OPC quality for representative tags, and run the same
import again to check for zero pending writes.

## Run the offline tests

```sh
python3 tools/xsyimport/test_xsyimport.py
```

The tests use the RGTCR samples and mock the Gateway tag API for role checks, stale previews,
write failures, and provider-root documentation updates. Regenerate the Perspective project with
`python3 tools/xsyimport/build_view.py` after editing the view generator.

## Rules the planner follows

- **Only HMI variables** are imported. A DDT variable brings its whole structure.
- **New tags** go to a group folder under the provider root, chosen by UDT type (table below). Moving them by hand
  is fine: they are found by PLC identity next run.
- **New UDTs** go flat at the `_types_` root of the provider; an instance's `typeId` is the plain UDT name
  (`T_Motor`). Nested types are created first.
- **Existing UDTs** are extended only: missing members are added. Members that differ, or that are no longer in the
  PLC, are reported, never changed or deleted.
- **Existing tags** are matched by PLC identity (instance `Tag` parameter, or the atomic OPC item name), anywhere
  in the provider. Type or data-type differences are reported as conflicts and not changed.
- **Name clash:** a tag with the same name already directly in the same group folder that is not the same PLC variable
  is skipped and reported. Names are tracked per folder, not per provider. A folder of that name is not a clash for an array.
- **Documentation:** a non-empty PLC comment overwrites the Ignition description. A blank comment never does.
- **Skipped, with a reason:** types that are neither elementary nor defined in the export, a layout file or EFCLib v1
  (for example the I/O card types `T_U_*`), and any variable or UDT that depends on such a type.

## Grouping

A UDT instance of type `X` goes to `<group(X)>/<name>`. An array of UDT goes to `<group(element type)>/<name>/_i`.
Atomic tags and arrays of elementary types go to `Other/<name>`. Group folders are created if missing. Change the
rules with the `groups` option: an ordered list of `(regex, folder)` pairs (default `xsyimport.GROUPS`).

| Folder | UDT type names (regex, `re.match`, case-sensitive, first match wins) |
|---|---|
| Process Values | `^(T_AI\|DDT_Process_Value\|AI_Sensors\|PV_.*)$` |
| Motors | `^(T_Motor\|T_VFD)$` |
| Valves | `^(T_DValve\|T_CValve\|DDT_Valve\|Valve)$` |
| Digital Inputs | `^(T_DI\|DI_Sensors\|DDT_Discrete)$` |
| Pumps | `^(T_PumpDS\|T_PumpProt\|T_DosePump\|Vacuum)$` |
| Stations | `^(T_Station\|DDT_Station\|FillStn)$` |
| Scales | `^(T_Scale\|DDT_Scale\|Scale)$` |
| Tanks | `^T_Tank$` |
| Heaters | `^(T_Heater\|T_HeatEx)$` |
| Compressors | `^T_Compressor$` |
| Devices | `^(DDT_Device\|DevCtrl)$` |
| Sequences | `^(DDT_Seq\|T_Phase)$` |
| Setpoints | `^Setpoint$` |
| Units | `^(Unit\|T_Unit)$` |
| Variables | `^Variables` |
| Other | everything else: unmatched UDT types, atomic tags, arrays of elementary types |

## Open points (see the strategy doc)

- UDT name is the XSY DDT name. The interface contract says `T_` names. Decision needed.
- OPC item path is `ns=2;s=0:<name>`. The live tags also use `nsu=...;s=0:<name>`. Confirm.
- Arrays of DDTs (`Station`, `Scale`, `Spare_Valve`) are built as `<group>/<name>/_i`.
