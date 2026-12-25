# ha-config-slicer

Mirror a UI-managed Home Assistant config into a tidy, redacted Git repo.

Your automations stay in `automations.yaml`, so the HA editor keeps working. These scripts
split a downloaded copy into one file per automation, script, scene and template sensor,
grouped into project folders with generated README tables.

- One way only: nothing is written back to Home Assistant
- Nothing is committed or pushed for you
- Exports dashboards to YAML
- Redacts common credential patterns and scans for leaks

See [tools/README.md](tools/README.md) to set it up. To have an AI assistant
make changes for you, see [using Claude](tools/claude.md).

> **Warning:** redaction is pattern-based and will not catch every secret. Keep your config
> repository private and read the diff before committing.

## Files

| File | Purpose |
|---|---|
| [README.md](README.md) | This overview |
| [LICENSE](LICENSE) | GNU GPL v3 licence text (v3 or later applies) |
| [tools/README.md](tools/README.md) | Setup guide and refresh runbook |
| [tools/claude.md](tools/claude.md) | Optional: using Claude to update Home Assistant and Git |
| [tools/refresh.py](tools/refresh.py) | Splits your HA files into per-project files and updates READMEs |
| [tools/dashboards.py](tools/dashboards.py) | Converts dashboard files to YAML |
| [tools/check.py](tools/check.py) | Validates YAML and READMEs, and scans for leaked secrets |
| [tools/helpers_check.py](tools/helpers_check.py) | Compares recorded helpers with those in HA |
| [tools/hacommon.py](tools/hacommon.py) | Code shared by the scripts |
| [tools/mapping.example.yaml](tools/mapping.example.yaml) | Example of which item goes in which project; copy to `mapping.yaml` |
| [tools/redaction_rules.yaml](tools/redaction_rules.yaml) | Patterns for hiding credentials |
| [tools/leak_allowlist.txt](tools/leak_allowlist.txt) | Known false positives for the leak scan |

## Licence

Copyright (C) 2026 kesawi

Released under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-or-later): version 3 or any later version, with no warranty.
