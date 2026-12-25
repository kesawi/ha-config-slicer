#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare helper entity ids defined in the repo with the helpers that exist in live HA.

    python3 -I tools/helpers_check.py [--repo .] [--live tools/state/live_helpers.txt]

Repo side: every `<project>/helpers/*.yaml` file (UI helpers and config-entry helpers such as
integration/statistics/template/min_max/group/switch_as_x) is a list of entries with an
`entity_id`.
Live side: tools/state/live_helpers.txt, one entity id per line, written at refresh time from
live HA (by hand or by an AI assistant). It is generated, not kept in git history.

Prints helpers that exist live but not in the repo (ADDED in HA) and helpers in the repo
that are gone from HA (REMOVED from HA). Exit status: 0 identical, 1 differences, 2 input missing.
"""
import argparse
import importlib.util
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


def repo_helpers(repo):
    out = {}
    for dp, dn, fn in os.walk(repo):
        dn[:] = [d for d in dn if d != ".git"]
        if os.path.basename(dp) != "helpers":
            continue
        for f in sorted(fn):
            if not f.endswith(".yaml"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), repo).replace(os.sep, "/")
            data = C.ha_load(C.read_text(os.path.join(dp, f))) or []
            for h in data:
                if isinstance(h, dict) and "entity_id" in h:
                    out[h["entity_id"]] = rel
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Repo helpers vs live HA helpers")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--live", default=None, help="default: <repo>/tools/state/live_helpers.txt")
    args = ap.parse_args(argv)
    repo = os.path.abspath(args.repo)
    live_path = args.live or os.path.join(repo, "tools", "state", "live_helpers.txt")
    if not os.path.isfile(live_path):
        print("error: %s not found. Create it from live HA at refresh time "
              "(see tools/README.md)." % live_path, file=sys.stderr)
        return 2
    live = set()
    for ln in open(live_path, encoding="utf-8"):
        ln = ln.split("#", 1)[0].strip()
        if ln:
            if not re.match(r"^[a-z_]+\.[a-z0-9_]+$", ln):
                print("warning: ignoring malformed entity id line: %r" % ln[:60], file=sys.stderr)
                continue
            live.add(ln)
    repo_h = repo_helpers(repo)
    added = sorted(live - set(repo_h))
    removed = sorted(set(repo_h) - live)
    print("helpers in repo: %d, live: %d" % (len(repo_h), len(live)))
    if added:
        print("\nIn HA but not in the repo (ADDED - read the definition and add it to a project's helpers/):")
        for e in added:
            print("  " + e)
    if removed:
        print("\nIn the repo but not in HA (REMOVED - delete from helpers/ YAML and the README):")
        for e in removed:
            print("  %s  (%s)" % (e, repo_h[e]))
    if not added and not removed:
        print("helpers match.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
