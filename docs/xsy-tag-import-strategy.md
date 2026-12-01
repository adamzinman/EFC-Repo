# Control Expert Classic V16.2 XSY import into Ignition

The [standalone converter and Perspective workflow](../tools/xsyimport/README.md) share one
planner. The standalone converter runs in CPython and produces Tag Browser JSON. The
Perspective workflow runs in Jython on the Gateway and compares the proposed import with
the current provider before applying it. Ignition 8.1 is the first target. Repeat the dev
tests on 8.3 before deploying the upgraded workflow.

## Mapping decisions

| Input or setting | Behavior |
|---|---|
| XSY HMI flag | Only top-level variables with `IsVariableHMI="-1"` are eligible. The report includes the total, eligible, and excluded counts. An export with variables and no HMI attributes is refused. |
| DDT definitions and instances | Retain exported type names. Write definitions flat under `[provider]_types_`. Leave a move to contract `T_*` names or a type subfolder to a separate migration. |
| EFCLib v1 layouts | Confirmed layouts for matching names take precedence over the XSY. Layout differences are reported. Existing member configuration, including alarms and history, is preserved. |
| Derived function blocks | Skip DFB instances and types. If a DDT depends on a DFB, report and skip that variable as a whole. |
| x80 I/O cards | Skip `T_U_*` and report each reason. Add any verified card layout in a future release after checking it against Control Expert and the module's OPC UA nodes. BMXAMI0810 is the first candidate. |
| Elementary types and arrays | REAL maps to Float4. A one-dimensional elementary array uses one array tag. TIME remains Int4 milliseconds pending live range testing. |
| DDT arrays | Create one UDT instance per index, such as `Stations/Station/_1` for `Station[1]`. Preserve the XSY's declared bounds. Nested DDT arrays use the same representation inside the UDT definition. |
| OPC connection | Require its exact name at conversion time. Default the prefix to `ns=2;s=0:` and allow a verified per-connection `nsu=` prefix. |
| UDT bindings | Parameters are `OPC Prefix`, `OPC Server`, and `Tag`. Plain member paths use `{OPC Prefix}{Tag}.{TagName}`. Instances carry the selected prefix explicitly, including when they reuse an existing definition. |
| Initial values | XSY initial values are omitted from tag configuration. |

New tags use the planner's [group rules](../tools/xsyimport/xsyimport.py), such as `Valves`,
`Stations`, and `Other`. There is one target tag provider per project.

## Standalone Modbus mode

Select OPC or Modbus in the file-picker app or via `--method`. Modbus mode uses the
Control Expert `topologicalAddress` attribute and the configured Ignition Modbus device.
Every variable with an assigned address is eligible regardless of its HMI flag.
It emits scalar OPC tags and `<DDTName>_MB` instances using Ignition Modbus item paths.
Each definition uses the declared member order and M580 alignment rules from
[Schneider manual 35006144](https://www.se.com/us/en/download/document/35006144K01000/),
pages 128–129 and 151–154. BOOLs occupy one byte and use the value bit in the low or
high byte of the holding register. Sixteen-bit members align to a word and supported
32-bit members align to two words. The instance's `BaseAddress` includes the chosen
Ignition numbering adjustment. Bindings use the documented
[UDT parameter offsets](https://docs.inductiveautomation.com/docs/8.1/platform/tags/user-defined-types-udts/udt-parameters).

The workbook shows member byte offsets, resolved item paths, and any skips or overlaps.
Nested member folders preserve the XSY hierarchy. DDT layouts with unsupported members
are skipped as a unit because an unknown member size can shift every address that follows.
This currently includes DDTs with strings.

For dev acceptance, read a known coil, 16-bit register, two-register REAL, and register bit
from a disposable provider. Compare them with Control Expert and verify the configured
address base, unit ID, and word order against the workbook. Confirm mask-write support before
using register-bit writes.

## Collisions and reruns

- **Standalone JSON.** Import at the target provider root using **Ignore**. The file is planned
  from the XSY alone. This mode does not inspect a live provider or correlate moved tags, and
  **Ignore** skips an existing UDT definition as a whole.
- **Perspective.** Search the whole provider for existing PLC identities. Skip matching tags,
  including those moved or renamed in Designer. Report type mismatches, duplicate identities,
  stale entries, and possible renames without modifying them. Existing documentation stays in place.
- **Additive UDT updates.** Send missing members to their immediate parent using
  `system.tag.configure(..., "i")`. Compare the existing and planned layouts and keep
  existing members and properties. A detected difference is a warning. Validate the resulting
  configuration on both Gateway versions before enabling the flow for live providers.
- **Review and Apply.** Perspective keeps uploaded bytes on the Gateway with a 30-minute review
  window. Apply requires the Engineering role and checks the current write plan against the
  reviewed plan. If they differ, run a fresh dry run.

## Dev Gateway acceptance tests

Use a disposable provider on the exact 8.1 build. Record the Gateway build, OPC connection,
verified item prefix, quality codes, and before/after tag exports.

| Test | Expected outcome |
|---|---|
| Standalone JSON first import | Seed a disposable provider with the six existing definitions `DDT_Valve`, `DDT_Process_Value`, `DDT_Scale`, `DDT_Seq`, `DDT_Station`, and `DDT_Device`. Import at the provider root with **Ignore**. The existing definitions are preserved and new definitions and instances are created. Repeat against existing group folders to check how Ignore handles their children. |
| Perspective first import | Verify generated component type names, events and bidirectional fields in Designer. Confirm provider browse results and recursive configuration shapes for both the tags root and `_types_`. Check that authenticated Engineering users can apply and other users cannot. |
| Move and rerun | Move an imported UDT instance and an atomic tag into different folders. An unchanged XSY yields zero writes and no replacement tags at the original destinations. |
| Change the XSY | Add one HMI variable and one member to an existing DDT. Change an existing tag's comment and omit an existing member. Verify a new tag and an additive member write, including under a member folder. Compare existing members, alarms, history, documentation, and instance overrides. Require zero changes on the next unchanged run. |
| OPC mapping | Browse and read a scalar, a DDT member, a DDT array item, and an elementary array through the BMENUA0100. Compare raw OPC UA TIME with Int4 and Int8 at a normal duration and above `2,147,483,647 ms`. |
| Upload limit and 8.3 | Try the RGTCR sample and files just below and above 10 MB. Repeat first import, move/rerun, changed XSY, role denial, and OPC reads on an upgraded 8.3 copy. |

The offline RGTCR baseline is **496 total variables, 217 HMI-enabled, 279 excluded,
13 eligible variables skipped, 21 UDT definitions, and 222 tags or instances**. The live
Tag Browser import, member collision behavior, upload behavior, and 8.3 runtime tests are pending.
