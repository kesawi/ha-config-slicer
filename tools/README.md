# Refresh runbook

Python 3 and PyYAML are required. Run everything from the root of your config repository.

## Setup

1. Copy `tools/` into a **private** repository.
2. Copy `tools/mapping.example.yaml` to `tools/mapping.yaml` and edit it.
3. Add `.gitignore` entries for `secrets.yaml`, `*.pem`, `*.key`, `.storage/` and `tools/state/live_helpers.txt`.

## Inputs

Download these from Home Assistant into one empty folder (`SRC`): `automations.yaml`,
`scripts.yaml`, `scenes.yaml`, `templates.yaml`, any files listed under `files:` in the
mapping and, for dashboards, the `.storage/lovelace*` files. Never include `secrets.yaml`,
certificates or keys.

Create `tools/state/automation_states.json`, mapping each automation alias to `on`, `off`
or `varies`:

```json
{"Porch light at sunset": "on"}
```

## Refresh

1. `python3 -I tools/refresh.py --src SRC --dry-run`
2. `python3 -I tools/refresh.py --src SRC` (add `--prune` to delete removed items)
3. `python3 -I tools/dashboards.py --src SRC` (optional)
4. `python3 -I tools/helpers_check.py` (optional, see below)
5. `python3 -I tools/check.py`
6. Review `git diff`, then commit.

Exit status 2 from `refresh.py` or `dashboards.py` means something is unmapped and nothing
was written.

## Recording helpers

UI-created helpers are not exported by these scripts. To record them, write each definition
to `<project>/helpers/<type>.yaml` as a list of entries with `entity_id`, `name` and options.
`helpers_check.py` compares those files with `tools/state/live_helpers.txt`, one live helper
entity id per line.

## READMEs

`refresh.py` creates a README in each new project directory and regenerates only its
`Contents`, `Helpers` and `Depends on / used by` sections. Write your notes between the
`authored:begin` and `authored:end` markers.

## Redaction and leak scan

`redaction_rules.yaml` holds regex rules applied to everything `refresh.py` and
`dashboards.py` write. `check.py` scans for credentials that were missed and lists IP
addresses, MAC addresses, hostnames and email-like strings for you to review. False
positives go in `leak_allowlist.txt`.

## To use with Claude

To have Claude update Home Assistant and keep the repository in step, see
[claude.md](claude.md).

## Files

| File | Purpose |
|---|---|
| [README.md](README.md) | Setup guide and refresh runbook |
| [claude.md](claude.md) | Optional: using Claude to update Home Assistant and Git |
| [refresh.py](refresh.py) | Splits your HA files into per-project files and updates READMEs |
| [dashboards.py](dashboards.py) | Converts dashboard files to YAML |
| [check.py](check.py) | Validates YAML and READMEs, and scans for leaked secrets |
| [helpers_check.py](helpers_check.py) | Compares recorded helpers with those in HA |
| [hacommon.py](hacommon.py) | Code shared by the scripts |
| [mapping.example.yaml](mapping.example.yaml) | Example of which item goes in which project; copy to `mapping.yaml` |
| [redaction_rules.yaml](redaction_rules.yaml) | Patterns for hiding credentials |
| [leak_allowlist.txt](leak_allowlist.txt) | Known false positives for the leak scan |
