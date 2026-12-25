#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Convert Lovelace .storage JSON files downloaded from HA into the YAML files under the
dashboards/ folders of this repo.

    python3 -I tools/dashboards.py --src DIR [--repo .] [--dry-run]

Inputs (in --src, upload prefixes like 0123abcd- ignored, newest wins): lovelace.<id> files,
lovelace_dashboards and lovelace_resources. Which file goes where is defined in
tools/mapping.yaml (`dashboards`, `dashboard_registry`, `dashboard_resources`).

Every file is re-read and compared with the JSON data (round-trip check) before it is written;
the redaction rules are applied to the text first.
Exit status: 0 ok, 2 when a lovelace.* file or a registry dashboard is not mapped
(nothing is written then), 1 on other errors.
"""
import argparse
import importlib.util
import json
import os
import re
import sys


def _load_common():
    sys.dont_write_bytecode = True
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("hacommon", os.path.join(here, "hacommon.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


C = _load_common()
yaml = C.yaml


class Dumper(yaml.SafeDumper):
    pass


def _str(dumper, v):
    # multi-line strings without trailing spaces/tabs are written as literal blocks
    if "\n" in v and not re.search(r"[ \t]\n|\t", v):
        return dumper.represent_scalar("tag:yaml.org,2002:str", v, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", v)


Dumper.add_representer(str, _str)


def render(obj, header):
    return header + yaml.dump(obj, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=10000)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lovelace JSON (.storage) -> YAML dashboards")
    ap.add_argument("--src", required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--mapping", default=None, help="mapping.yaml (default: next to this script)")
    ap.add_argument("--rules", default=None, help="redaction_rules.yaml (default: next to this script)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    src, repo = os.path.abspath(args.src), os.path.abspath(args.repo)
    mp = yaml.safe_load(open(args.mapping or os.path.join(C.default_tools_dir(), "mapping.yaml"),
                             encoding="utf-8"))
    dash = mp["dashboards"]

    # unmapped lovelace.* files in the source
    unmapped = []
    for fn in sorted(os.listdir(src)):
        n = C.strip_hash(fn)
        if n.startswith("lovelace.") and n not in dash:
            unmapped.append("file: " + n)
    reg_path = C.find_source(src, mp["dashboard_registry"]["source"])
    registry = None
    if reg_path:
        registry = json.load(open(reg_path, encoding="utf-8"))["data"]
        known_urls = {d["url_path"] for d in dash.values()}
        for it in registry.get("items", []):
            if it.get("mode") == "storage" and it.get("url_path") not in known_urls:
                unmapped.append("registry dashboard: %s (url_path %s)" % (it.get("title"), it.get("url_path")))
    if unmapped:
        print("DASHBOARDS STOPPED - nothing written. Unmapped (add to tools/mapping.yaml `dashboards`):")
        for u in unmapped:
            print("  " + u)
        return 2

    jobs = []   # (dest, text, label)
    for key, d in sorted(dash.items()):
        p = C.find_source(src, key)
        if not p:
            print("warning: %s not found in --src, %s left untouched" % (key, d["dest"]))
            continue
        doc = json.load(open(p, encoding="utf-8"))
        data = doc["data"]["config"]
        header = "# Dashboard: %s (url_path: %s)\n# Exported from .storage/%s; restore via Raw configuration editor.\n" % (
            d["title"], d["url_path"], doc["key"])
        jobs.append((d["dest"], render(data, header), data, "%d views" % len(data.get("views", []))))
        if registry:
            for it in registry.get("items", []):
                if it.get("url_path") == d["url_path"] and it.get("title") != d["title"]:
                    print("warning: title of %s in the registry is %r, mapping says %r"
                          % (d["url_path"], it.get("title"), d["title"]))
    for sect in ("dashboard_registry", "dashboard_resources"):
        s = mp[sect]
        p = C.find_source(src, s["source"])
        if not p:
            print("warning: %s not found in --src, %s left untouched" % (s["source"], s["dest"]))
            continue
        data = json.load(open(p, encoding="utf-8"))["data"]
        jobs.append((s["dest"], render(data, "# %s\n" % s["header"]), data, "%d items" % len(data.get("items", []))))

    rules = C.load_rules(args.rules or os.path.join(C.default_tools_dir(), "redaction_rules.yaml"))
    added = changed = same = 0
    for dest, text, data, note in jobs:
        hits = []
        text = C.redact(text, dest, rules, hits)
        for h in hits:
            print("  redacted %s:%d  %s" % h)
        # round-trip check: what we write must load back to the exact JSON data
        # (only possible when no redaction rule rewrote anything)
        back = yaml.safe_load(text)
        if not hits and back != data:
            print("error: round-trip mismatch for %s, nothing written" % dest, file=sys.stderr)
            return 1
        full = os.path.join(repo, dest)
        if os.path.isfile(full):
            if C.read_text(full) == text:
                same += 1
                status = "unchanged"
            else:
                changed += 1
                status = "CHANGED"
        else:
            added += 1
            status = "ADDED"
        print("  %-9s %s (%s)" % (status, dest, note))
        if not args.dry_run and status != "unchanged":
            C.write_text(full, text)
    print("dashboards: added %d, changed %d, unchanged %d%s" % (added, changed, same,
                                                                " (dry run)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
