#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Re-slice the HA files downloaded from production into this repo, in place.

    python3 -I tools/refresh.py --src DIR [--repo .] [--states tools/state/automation_states.json]
                                [--dry-run] [--prune] [--report PATH]

What it does (see tools/README.md for the full runbook):
  * finds the downloaded files in --src (an 8-hex-char upload prefix such as 0123abcd- is
    ignored; the newest match wins),
  * slices automations/scripts/scenes/templates into one verbatim file per item, applies the
    redaction rules, and writes them to the project directories named in tools/mapping.yaml,
  * regenerates ONLY the `## Contents`, `## Helpers` and `## Depends on / used by` sections of
    each project README (everything else, including the authored block, is left byte-for-byte),
  * never deletes anything it does not generate; an item that vanished from the source is
    reported as REMOVED and its slice file is deleted only with --prune (and not --dry-run).

Unmapped automations/scripts/scenes/templates (or automations with no entry in the states
file) stop the run with exit status 2 before anything is written.
"""
import argparse
import glob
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

KIND_ORDER = {"Automation": 0, "Script": 1, "Scene": 2, "Template": 3, "Core config": 4,
              "ESPHome": 5, "Legacy": 7}
GENERATED = ["Contents", "Helpers", "Depends on / used by"]
AUTH_BEGIN = "<!-- authored:begin -->"
AUTH_END = "<!-- authored:end -->"


class Report:
    def __init__(self):
        self.blocking = []     # reasons the run must stop with exit 2
        self.unmapped = []
        self.warnings = []
        self.hits = []         # (rel, line, rule)
        self.added = []
        self.changed = []
        self.removed = []      # (rel, deleted?)
        self.unchanged = 0
        self.readme_sections = []   # (readme rel, section name, 'updated'|'inserted')
        self.new_projects = []


# ------------------------------------------------------------------ working tree overlay
class Tree:
    """Repo on disk plus pending writes/deletes, so --dry-run can compute README output
    exactly as a real run would."""

    def __init__(self, root):
        self.root = root
        self.pending = {}
        self.deleted = set()

    def path(self, rel):
        return os.path.join(self.root, rel)

    def exists(self, rel):
        if rel in self.deleted:
            return False
        return rel in self.pending or os.path.isfile(self.path(rel))

    def read(self, rel):
        if rel in self.pending:
            return self.pending[rel]
        return C.read_text(self.path(rel))

    def write(self, rel, text):
        self.deleted.discard(rel)
        self.pending[rel] = text

    def delete(self, rel):
        self.pending.pop(rel, None)
        self.deleted.add(rel)

    def files(self):
        out = set()
        for dp, dn, fn in os.walk(self.root):
            dn[:] = [d for d in dn if d != ".git"]
            for f in fn:
                out.add(os.path.relpath(os.path.join(dp, f), self.root).replace(os.sep, "/"))
        out |= set(self.pending)
        return sorted(out - self.deleted)


# ------------------------------------------------------------------ slicing
class Item:
    def __init__(self, project, kind, rel, title, state, desc, text, dest):
        self.project, self.kind, self.rel = project, kind, rel
        self.title, self.state, self.desc = title, state, desc
        self.text, self.dest = text, dest


def top_level_starts(lines):
    return [i for i, l in enumerate(lines) if l.startswith("- ")]


def slice_automations(text, amap, states, rules, rep, layout):
    lines = text.split("\n")
    starts = top_level_starts(lines)
    whole = C.ha_load(text) or []
    if len(starts) != len(whole):
        rep.blocking.append("automations.yaml: top-level '- ' lines (%d) differ from parsed items (%d)"
                            % (len(starts), len(whole)))
        return []
    items, seen = [], {}
    for idx, s in enumerate(starts):
        e = starts[idx + 1] if idx + 1 < len(starts) else len(lines)
        chunk = "\n".join(lines[s:e]).rstrip() + "\n"
        a = C.ha_load(chunk)[0]
        if a != whole[idx]:
            rep.blocking.append("automations.yaml: item %d does not round-trip as a slice" % (idx + 1))
            continue
        alias = a.get("alias")
        if not alias:
            rep.unmapped.append("automation without alias (item %d, line %d)" % (idx + 1, s + 1))
            continue
        dest = amap.get(alias)
        if dest is None:
            rep.unmapped.append("automation: %s" % alias)
            continue
        if alias not in states:
            rep.blocking.append("automation has no HA state in the states file: %s" % alias)
            continue
        fn = C.slug(alias) + ".yaml"
        rel = "%s/%s/%s" % (dest, layout["automations"], fn)
        if rel in seen:
            rep.blocking.append("two automations map to the same file %s: %s / %s" % (rel, seen[rel], alias))
            continue
        seen[rel] = alias
        red = C.redact(chunk, rel, rules, rep.hits)
        items.append(Item(dest, "Automation", "%s/%s" % (layout["automations"], fn), alias,
                          states[alias], C.first_para(a.get("description")), red, rel))
    return items


def slice_scripts(text, smap, rules, rep, layout):
    lines = text.split("\n")
    keyrx = re.compile(r"^([A-Za-z0-9_]+):\s*$")
    starts = [(i, keyrx.match(l).group(1)) for i, l in enumerate(lines) if keyrx.match(l)]
    whole = C.ha_load(text) or {}
    if len(starts) != len(whole):
        rep.blocking.append("scripts.yaml: top-level keys (%d) differ from parsed scripts (%d)"
                            % (len(starts), len(whole)))
        return []
    items = []
    for idx, (s, key) in enumerate(starts):
        e = starts[idx + 1][0] if idx + 1 < len(starts) else len(lines)
        chunk = "\n".join(lines[s:e]).rstrip() + "\n"
        if C.ha_load(chunk).get(key) != whole[key]:
            rep.blocking.append("scripts.yaml: script %s does not round-trip as a slice" % key)
            continue
        dest = smap.get(key)
        if dest is None:
            rep.unmapped.append("script: %s" % key)
            continue
        rel = "%s/%s/%s.yaml" % (dest, layout["scripts"], key)
        red = C.redact(chunk, rel, rules, rep.hits)
        items.append(Item(dest, "Script", "%s/%s.yaml" % (layout["scripts"], key),
                          (whole[key] or {}).get("alias", key), "n/a",
                          C.first_para((whole[key] or {}).get("description")), red, rel))
    return items


def slice_scenes(text, cmap, rules, rep, layout):
    lines = text.split("\n")
    starts = top_level_starts(lines)
    whole = C.ha_load(text) or []
    if len(starts) != len(whole):
        rep.blocking.append("scenes.yaml: top-level '- ' lines (%d) differ from parsed scenes (%d)"
                            % (len(starts), len(whole)))
        return []
    items = []
    for idx, s in enumerate(starts):
        e = starts[idx + 1] if idx + 1 < len(starts) else len(lines)
        chunk = "\n".join(lines[s:e]).rstrip() + "\n"
        sc = C.ha_load(chunk)[0]
        if sc != whole[idx]:
            rep.blocking.append("scenes.yaml: item %d does not round-trip as a slice" % (idx + 1))
            continue
        name = sc.get("name")
        dest = cmap.get(name)
        if dest is None:
            rep.unmapped.append("scene: %s" % name)
            continue
        fn = C.slug(name) + ".yaml"
        rel = "%s/%s/%s" % (dest, layout["scenes"], fn)
        red = C.redact(chunk, rel, rules, rep.hits)
        items.append(Item(dest, "Scene", "%s/%s" % (layout["scenes"], fn), name, "n/a", "", red, rel))
    return items


def slice_templates(text, tmap, rules, rep, layout):
    lines = text.split("\n")
    item_starts = top_level_starts(lines)
    whole = C.ha_load(text) or []
    if len(item_starts) != len(whole):
        rep.blocking.append("templates.yaml: top-level '- ' lines (%d) differ from parsed items (%d)"
                            % (len(item_starts), len(whole)))
        return []
    # comment / blank lines directly above an item travel with that item
    chunk_starts = []
    for i in item_starts:
        j = i
        while j > 0 and (lines[j - 1].startswith("#") or lines[j - 1].strip() == ""):
            j -= 1
        chunk_starts.append(j)
    nm = re.compile(r'^\s*(?:-\s+)?name:\s*"?([^"\n]+?)"?\s*$', re.M)
    items = []
    for idx, cs in enumerate(chunk_starts):
        ce = chunk_starts[idx + 1] if idx + 1 < len(chunk_starts) else len(lines)
        chunk = "\n".join(lines[cs:ce]).strip("\n") + "\n"
        body = "\n".join(lines[item_starts[idx]:ce]).rstrip() + "\n"
        if C.ha_load(body)[0] != whole[idx]:
            rep.blocking.append("templates.yaml: item %d does not round-trip as a slice" % (idx + 1))
            continue
        names = nm.findall(body)
        if not names:
            rep.unmapped.append("template item %d (line %d) has no name:" % (idx + 1, item_starts[idx] + 1))
            continue
        first = names[0]
        dest = tmap.get(first)
        if dest is None:
            rep.unmapped.append("template: %s" % first)
            continue
        fn = C.slug(first) + ".yaml"
        rel = "%s/%s/%s" % (dest, layout["templates"], fn)
        red = C.redact(chunk, rel, rules, rep.hits)
        title = ", ".join(names[:4]) + (" (+%d more)" % (len(names) - 4) if len(names) > 4 else "")
        items.append(Item(dest, "Template", "%s/%s" % (layout["templates"], fn), title, "n/a", "", red, rel))
    return items


# ------------------------------------------------------------------ README generation
def contents_table(items):
    items = sorted(items, key=lambda x: (KIND_ORDER.get(x.kind, 9), x.rel))
    rows = ["| Type | Name | File | HA state | Notes |", "|---|---|---|---|---|"]
    for it in items:
        rows.append("| %s | %s | `%s` | %s | %s |" % (it.kind, it.title.replace("|", "\\|"), it.rel,
                                                       it.state, it.desc))
    return rows


def find_sections(text):
    """[(name, start, end)] of `## ` sections located after the authored block."""
    base = 0
    if AUTH_END in text:
        base = text.index(AUTH_END) + len(AUTH_END)
    heads = [(m.group(1).strip(), m.start()) for m in re.finditer(r"^## (.+?)[ \t]*$", text[base:], re.M)]
    out = []
    for i, (name, st) in enumerate(heads):
        en = heads[i + 1][1] + base if i + 1 < len(heads) else len(text)
        out.append((name, st + base, en))
    return out


def merge_contents(old_core, table):
    lines = old_core.split("\n")
    i = next((k for k, l in enumerate(lines) if l.startswith("|")), None)
    if i is None:
        return old_core.rstrip("\n") + "\n\n" + "\n".join(table)
    j = i
    while j < len(lines) and lines[j].startswith("|"):
        j += 1
    return "\n".join(lines[:i] + table + lines[j:])


def upsert(text, name, new_core_fn, create):
    """Replace section `name` (keeping its trailing blank lines), or insert it when absent and
    create is true. new_core_fn(old_core or None) -> new core text without trailing newline,
    or None to leave things alone. Returns (text, 'updated'|'inserted'|None)."""
    secs = find_sections(text)
    cur = next((s for s in secs if s[0] == name), None)
    if cur:
        _, st, en = cur
        old = text[st:en]
        core = old.rstrip("\n")
        tail = old[len(core):]
        new_core = new_core_fn(core)
        if new_core is None or new_core == core:
            return text, None
        return text[:st] + new_core + tail + text[en:], "updated"
    if not create:
        return text, None
    new_core = new_core_fn(None)
    if new_core is None:
        return text, None
    k = GENERATED.index(name)
    before = set(GENERATED[:k + 1])
    nxt = next((s for s in secs if s[0] not in before), None)
    if nxt:
        return text[:nxt[1]] + new_core + "\n\n" + text[nxt[1]:], "inserted"
    return text.rstrip("\n") + "\n\n" + new_core + "\n", "inserted"


def load_helpers(tree):
    """entity_id -> owning project dir, and per-project {type: [entity ids]}."""
    owner, per = {}, {}
    for rel in tree.files():
        m = re.match(r"^(.*)/helpers/([^/]+)\.yaml$", rel)
        if not m:
            continue
        proj, typ = m.group(1), m.group(2)
        data = C.ha_load(tree.read(rel)) or []
        ids = [h["entity_id"] for h in data if isinstance(h, dict) and "entity_id" in h]
        per.setdefault(proj, {})[typ] = ids
        for e in ids:
            owner[e] = proj
    return owner, per


def project_texts(tree, projects, removed_orphans, skip_dirs):
    files = tree.files()
    texts = {}
    for p in projects:
        buf = []
        pref = p + "/"
        for rel in files:
            if not rel.startswith(pref) or rel in removed_orphans:
                continue
            sub = rel[len(pref):]
            if "/helpers/" in "/" + sub or os.path.basename(sub) == "README.md":
                continue
            top = sub.split("/")[0]
            if "/" in sub and tree.exists("%s/%s/README.md" % (p, top)):
                continue
            if any(("/" + sub).startswith("/%s/" % d) for d in skip_dirs):
                continue
            try:
                buf.append(tree.read(rel))
            except (UnicodeDecodeError, OSError):
                pass
        texts[p] = "\n".join(buf)
    return texts


def generate_readmes(tree, mapping_dests, items_by_proj, rep, removed_orphans, root_rel="."):
    # projects = every directory with a README (except the root) + every mapped destination
    readme_dirs = {os.path.dirname(f) for f in tree.files()
                   if os.path.basename(f) == "README.md" and os.path.dirname(f) != ""}
    for d in sorted(mapping_dests - readme_dirs):
        title = d.split("/")[-1].replace("-", " ").title()
        tree.write(d + "/README.md",
                   "# %s\n\nTODO: one-line description of this project.\n\n%s\n"
                   "**Last verified:** not yet verified. **Status:** new project; README not yet written.\n%s\n\n"
                   "## Contents\n\n## Depends on / used by\n\n" % (title, AUTH_BEGIN, AUTH_END))
        rep.new_projects.append(d)
        readme_dirs.add(d)
    projects = sorted(readme_dirs)
    owner, per = load_helpers(tree)
    texts = project_texts(tree, projects, removed_orphans, skip_dirs=[])

    uses = {p: {} for p in projects}
    used_by = {p: {} for p in projects}
    for p in projects:
        for eid, own in owner.items():
            if own != p and re.search(r"(?<![A-Za-z0-9_.])" + re.escape(eid) + r"(?![A-Za-z0-9_])", texts[p]):
                uses[p].setdefault(own, set()).add(eid)
                used_by.setdefault(own, {}).setdefault(p, set()).add(eid)

    for p in projects:
        rel = p + "/README.md"
        text = tree.read(rel)
        orig = text
        has_items = bool(items_by_proj.get(p))
        is_project = (p in mapping_dests or p in per or has_items)

        # Contents
        if has_items:
            table = contents_table(items_by_proj[p])
            text, how = upsert(text, "Contents",
                               lambda core: merge_contents(core if core is not None else "## Contents", table),
                               create=True)
            if how:
                rep.readme_sections.append((rel, "Contents", how))

        elif p in mapping_dests or tree.exists(rel):
            # no generated items any more: empty a stale generated table, never anything else
            def emptied(core):
                if core is None or not any(l.startswith("| Type | Name | File") for l in core.split("\n")):
                    return None
                lines = core.split("\n")
                i = next(k for k, l in enumerate(lines) if l.startswith("|"))
                j = i
                while j < len(lines) and lines[j].startswith("|"):
                    j += 1
                return "\n".join(lines[:i] + lines[j:]).rstrip("\n")
            text, how = upsert(text, "Contents", emptied, create=False)
            if how:
                rep.readme_sections.append((rel, "Contents", "emptied: project has no generated items"))

        # Helpers
        if p in per:
            def helpers_core(_old, p=p):
                out = ["## Helpers", "",
                       "UI-created helpers owned by this project (definitions in `helpers/`).", ""]
                for typ in sorted(per[p]):
                    ids = per[p][typ]
                    out.append("- **%s** (%d): " % (typ, len(ids)) + ", ".join("`%s`" % e for e in ids))
                return "\n".join(out)
            text, how = upsert(text, "Helpers", helpers_core, create=True)
            if how:
                rep.readme_sections.append((rel, "Helpers", how))

        elif any(sec[0] == "Helpers" for sec in find_sections(text)):
            rep.warnings.append("%s has a Helpers section but no helpers/*.yaml files; review by hand" % rel)

        # Depends on / used by
        def depends_core(_old, p=p):
            out = ["## Depends on / used by", ""]
            if uses[p]:
                out += ["**Uses helpers defined in other projects:**", ""]
                for own in sorted(uses[p]):
                    out.append("- [%s](/%s/README.md): " % (own, own)
                               + ", ".join("`%s`" % e for e in sorted(uses[p][own])))
                out.append("")
            if used_by.get(p):
                out += ["**Its helpers are used by:**", ""]
                for user in sorted(used_by[p]):
                    out.append("- [%s](/%s/README.md): " % (user, user)
                               + ", ".join("`%s`" % e for e in sorted(used_by[p][user])))
                out.append("")
            if not uses[p] and not used_by.get(p):
                out.append("No cross-project helper dependencies found. Other dependencies "
                           "(integration entities, climate, notify services) are not tracked here.")
            return "\n".join(out).rstrip("\n")
        text, how = upsert(text, "Depends on / used by", depends_core, create=is_project)
        if how:
            rep.readme_sections.append((rel, "Depends on / used by", how))

        if text != orig:
            tree.write(rel, text)

    # parent index READMEs should link their child projects (report only, never edited)
    for p in projects:
        parent = os.path.dirname(p)
        if parent and tree.exists(parent + "/README.md"):
            link = "(%s/README.md)" % os.path.basename(p)
            if link not in tree.read(parent + "/README.md"):
                rep.warnings.append("%s/README.md does not link its child project %s"
                                    % (parent, os.path.basename(p)))


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", required=True, help="directory with the files downloaded from HA")
    ap.add_argument("--repo", default=".", help="repo root (default: current directory)")
    ap.add_argument("--states", default=None,
                    help="automation_states.json (default: <repo>/tools/state/automation_states.json)")
    ap.add_argument("--mapping", default=None, help="mapping.yaml (default: next to this script)")
    ap.add_argument("--rules", default=None, help="redaction_rules.yaml (default: next to this script)")
    ap.add_argument("--dry-run", action="store_true", help="compute and report, write nothing")
    ap.add_argument("--prune", action="store_true",
                    help="delete slice files whose item disappeared from the source")
    ap.add_argument("--report", default=None, help="also write the summary to this file")
    args = ap.parse_args(argv)

    here = C.default_tools_dir()
    repo = os.path.abspath(args.repo)
    src = os.path.abspath(args.src)
    mapping = yaml.safe_load(open(args.mapping or os.path.join(here, "mapping.yaml"), encoding="utf-8"))
    rules = C.load_rules(args.rules or os.path.join(here, "redaction_rules.yaml"))
    states_path = args.states or os.path.join(repo, "tools", "state", "automation_states.json")
    if not os.path.isdir(src):
        print("error: --src is not a directory: %s" % src, file=sys.stderr)
        return 1
    if not os.path.isdir(repo):
        print("error: --repo is not a directory: %s" % repo, file=sys.stderr)
        return 1
    try:
        states = json.load(open(states_path, encoding="utf-8"))
    except (OSError, ValueError) as ex:
        print("error: cannot read states file %s: %s" % (states_path, ex), file=sys.stderr)
        return 1
    bad = [k for k, v in states.items() if v not in ("on", "off", "varies")]
    if bad:
        print("error: states file has values other than on/off/varies for: %s" % ", ".join(bad), file=sys.stderr)
        return 1

    rep = Report()
    layout = mapping["layout"]
    amap = {}
    for d, aliases in mapping["automations"].items():
        for a in aliases:
            if a in amap:
                rep.blocking.append("mapping.yaml: automation listed twice: %s" % a)
            amap[a] = d

    tree = Tree(repo)
    items = []
    loaded = {}      # kind -> True when its source file was found
    srcs = {
        "automations": "automations.yaml", "scripts": "scripts.yaml",
        "scenes": "scenes.yaml", "templates": "templates.yaml",
    }
    for kind, name in srcs.items():
        path = C.find_source(src, name)
        if not path:
            rep.warnings.append("source file not found, %s left untouched: %s" % (kind, name))
            continue
        loaded[kind] = True
        text = C.read_text(path)
        if kind == "automations":
            items += slice_automations(text, amap, states, rules, rep, layout)
        elif kind == "scripts":
            items += slice_scripts(text, mapping["scripts"], rules, rep, layout)
        elif kind == "scenes":
            items += slice_scenes(text, mapping["scenes"], rules, rep, layout)
        else:
            items += slice_templates(text, mapping["templates"], rules, rep, layout)

    if loaded.get("automations"):
        in_src = {i.title for i in items if i.kind == "Automation"}
        mapped_missing = sorted(a for a in amap if a not in in_src and not rep.unmapped)
        for a in mapped_missing:
            rep.warnings.append("mapped automation no longer in automations.yaml: %s" % a)
        for a in sorted(set(states) - set(amap)):
            rep.warnings.append("states file lists an automation that is not in mapping.yaml: %s" % a)

    # whole files
    for f in mapping.get("files", []):
        path = C.find_source(src, f["source"], f.get("contains"))
        dest = "%s/%s" % (f["project"], f["path"])
        if not path:
            rep.warnings.append("source file not found, %s left untouched: %s" % (dest, f["source"]))
            continue
        red = C.redact(C.read_text(path), dest, rules, rep.hits)
        if not red.endswith("\n"):
            red += "\n"
        if f.get("in_readme", True):
            notes = f.get("notes", "")
            if "{first_name}" in notes:
                m = re.search(r"^\s*(?:-\s+)?name:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", red, re.M)
                notes = notes.replace("{first_name}", m.group(1) if m else "?")
            items.append(Item(f["project"], f["type"], f["path"], f["title"], "n/a", notes, red, dest))
        else:
            items.append(Item(f["project"], "_hidden", f["path"], f["path"], "n/a", "", red, dest))

    # stop before touching anything when the mapping is incomplete
    if rep.unmapped or rep.blocking:
        out = ["REFRESH STOPPED - nothing was written."]
        if rep.unmapped:
            out += ["", "UNMAPPED items (add them to tools/mapping.yaml, then re-run):"]
            out += ["  " + u for u in rep.unmapped]
        if rep.blocking:
            out += ["", "BLOCKING problems:"] + ["  " + b for b in rep.blocking]
        emit(out, args.report)
        return 2

    # removal detection: generated slice dirs whose file is no longer produced
    wanted = {it.dest for it in items}
    sub_kind = {layout["automations"]: "automations", layout["scripts"]: "scripts",
                layout["scenes"]: "scenes", layout["templates"]: "templates"}
    orphans = set()
    for rel in tree.files():
        m = re.match(r"^(.+)/([^/]+)/([^/]+\.yaml)$", rel)
        if m and m.group(2) in sub_kind and loaded.get(sub_kind[m.group(2)]) and rel not in wanted \
                and os.path.dirname(os.path.dirname(rel)) != "":
            orphans.add(rel)
    for rel in sorted(orphans):
        rep.removed.append((rel, bool(args.prune and not args.dry_run)))

    # write slices / files
    for it in sorted(items, key=lambda x: x.dest):
        if tree.exists(it.dest):
            if tree.read(it.dest) == it.text:
                rep.unchanged += 1
                continue
            rep.changed.append(it.dest)
        else:
            rep.added.append(it.dest)
        tree.write(it.dest, it.text)

    if args.prune and not args.dry_run:
        for rel in orphans:
            tree.delete(rel)

    items_by_proj = {}
    for it in items:
        if it.kind != "_hidden":
            items_by_proj.setdefault(it.project, []).append(it)
    dests = set(items_by_proj) | {it.project for it in items}
    generate_readmes(tree, dests, items_by_proj, rep,
                     removed_orphans=set(orphans), root_rel=".")

    # README writes count as added/changed too
    readme_changed = []
    for rel, text in tree.pending.items():
        if rel.endswith("README.md"):
            if os.path.isfile(tree.path(rel)):
                if C.read_text(tree.path(rel)) != text:
                    readme_changed.append(rel)
            else:
                readme_changed.append(rel + " (new)")
    # slices that were "written" but equal to disk are not in pending-with-difference
    if not args.dry_run:
        for rel, text in tree.pending.items():
            if os.path.isfile(tree.path(rel)) and C.read_text(tree.path(rel)) == text:
                continue
            C.write_text(tree.path(rel), text)
        for rel in tree.deleted:
            p = tree.path(rel)
            if os.path.isfile(p):
                os.remove(p)
                d = os.path.dirname(p)
                if not os.listdir(d):
                    os.rmdir(d)

    out = ["REFRESH %s" % ("DRY RUN (nothing written)" if args.dry_run else "COMPLETE"),
           "",
           "files added: %d, changed: %d, unchanged: %d, removed-from-source: %d, READMEs changed: %d"
           % (len(rep.added), len(rep.changed), rep.unchanged, len(rep.removed), len(readme_changed))]
    for label, lst in (("ADDED", rep.added), ("CHANGED", rep.changed), ("README CHANGED", readme_changed)):
        if lst:
            out += ["", label + ":"] + ["  " + x for x in sorted(lst)]
    if rep.removed:
        out += ["", "REMOVED from source:"]
        for rel, gone in rep.removed:
            out.append("  %s  (%s)" % (rel, "deleted" if gone else "kept; re-run with --prune to delete"))
    if rep.new_projects:
        out += ["", "NEW project directories (README skeleton created, needs an intro and authored block):"]
        out += ["  " + d for d in rep.new_projects]
    if rep.readme_sections:
        out += ["", "README sections regenerated:"]
        out += ["  %s: %s (%s)" % s for s in rep.readme_sections]
    out += ["", "REDACTIONS applied (location and rule only): %d" % len(rep.hits)]
    out += ["  %s:%d  %s" % h for h in sorted(rep.hits)]
    out += ["", "UNMAPPED items: 0"]
    if rep.warnings:
        out += ["", "WARNINGS:"] + ["  " + w for w in rep.warnings]
    emit(out, args.report)
    return 0


def emit(lines, report_path):
    text = "\n".join(lines) + "\n"
    sys.stdout.write(text)
    if report_path:
        C.write_text(os.path.abspath(report_path), text)


if __name__ == "__main__":
    sys.exit(main())
