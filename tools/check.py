#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validation and leak scan. Run before ANY commit; exit status is non-zero on any failure.

    python3 -I tools/check.py [--repo .] [--states tools/state/automation_states.json]
                              [--allowlist tools/leak_allowlist.txt] [--show-values]

Checks
  (a) every .yaml/.yml/.json file parses (custom tags such as !secret/!include/!input are fine)
  (b) README hygiene: authored markers balanced, relative links resolve, every Contents row
      points at an existing file, automation rows match the states file, and every generated
      slice file is listed in a README
  (c) secret scan: password/token/api key/bearer/network key values must be <REDACTED> or
      !secret; known false positives go in tools/leak_allowlist.txt
  (d) INFORMATIONAL inventory of IPv4/MAC/hostname/email-like strings per file (never fails)
  (e) the same secret scan covers tools/ itself, and tools/ must not hard-code absolute
      machine or session paths
Values are never printed unless --show-values is given (inventory only).
"""
import argparse
import fnmatch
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

AUTH_BEGIN = "<!-- authored:begin -->"
AUTH_END = "<!-- authored:end -->"
SLICE_DIRS = ("automations", "scripts", "scenes", "templates")

SECRET_KV = re.compile(
    r"""(?ix)
    (password|passwd|token|api[_-]?key|apikey|secret|network_key|bearer)
    \\?["']?\s*[:=]\s*\\?["']?
    (?!<REDACTED>|!secret)
    [^\s\\"'\)]+""")
# the keyword pieces are split so this file does not trip its own scan
AUTH_HDR = re.compile(r"(?i)\b" + "bear" + r"er\s+(?!<REDACTED>)[A-Za-z0-9._~+/=-]{12,}")
JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}")
PRIVKEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
NETKEY_LIST = re.compile(r"^[ \t]*network" + r"_key:[ \t]*\n[ \t]+-[ \t]*\d+", re.M)

IPV4 = re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])")
MAC = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")
HOST = re.compile(r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|au|nz|uk|local|lan|home|dev|app|cloud|me|co|info)\b", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
ABS_PATH = re.compile(r"(?<![\w.])/(?:root|home/claude|tmp/claude)[/\w.-]*")

SKIP_DIRS = {".git"}


class Result:
    def __init__(self):
        self.fail = []
        self.notes = []

    def f(self, where, msg):
        self.fail.append("%s: %s" % (where, msg))


def walk(root):
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        for f in sorted(fn):
            full = os.path.join(dp, f)
            yield os.path.relpath(full, root).replace(os.sep, "/"), full


def read_or_none(path):
    try:
        return C.read_text(path)
    except (UnicodeDecodeError, OSError):
        return None


def load_allowlist(path):
    out = []
    if path and os.path.isfile(path):
        for ln in open(path, encoding="utf-8"):
            ln = ln.rstrip("\n")
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            if "::" not in ln:
                continue
            glob, rx = ln.split("::", 1)
            out.append((glob.strip(), re.compile(rx.strip())))
    return out


def allowed(rel, line, allow):
    return any(fnmatch.fnmatch(rel, g) and rx.search(line) for g, rx in allow)


# ------------------------------------------------------------------ (a)
def check_parse(files, res):
    n = 0
    for rel, text in files:
        if rel.endswith((".yaml", ".yml")):
            try:
                C.ha_load_all(text)
                n += 1
            except Exception as ex:  # yaml.YAMLError and friends
                res.f(rel, "YAML does not parse (%s)" % str(ex).split("\n")[0][:100])
        elif rel.endswith(".json"):
            try:
                json.loads(text)
                n += 1
            except ValueError as ex:
                res.f(rel, "JSON does not parse (%s)" % str(ex)[:100])
    return n


# ------------------------------------------------------------------ (b)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
ROW = re.compile(r"^\| ([A-Za-z][A-Za-z ]*) \| (.+?) \| `([^`]+)` \| (on|off|varies|n/a) \|")


def strip_code(text):
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def check_readmes(repo, files, states, res):
    listed = set()
    seen_states = {}
    names = dict(files)
    n = 0
    for rel, text in files:
        if os.path.basename(rel) != "README.md" or rel.startswith("tools/"):
            continue
        n += 1
        d = os.path.dirname(rel)
        nb, ne = text.count(AUTH_BEGIN), text.count(AUTH_END)
        if rel != "README.md" or nb or ne:
            if nb != 1 or ne != 1:
                res.f(rel, "authored markers unbalanced (begin=%d, end=%d)" % (nb, ne))
            elif text.index(AUTH_BEGIN) > text.index(AUTH_END):
                res.f(rel, "authored:end comes before authored:begin")
        for m in LINK.finditer(strip_code(text)):
            tgt = m.group(1)
            if re.match(r"^[a-z][a-z0-9+.-]*:", tgt) or tgt.startswith("#"):
                continue
            tgt = re.split(r"[#?]", tgt)[0]
            if not tgt:
                continue
            full = os.path.join(repo, tgt.lstrip("/")) if tgt.startswith("/") else os.path.join(repo, d, tgt)
            if not os.path.exists(os.path.normpath(full)):
                res.f(rel, "link does not resolve: %s" % m.group(1))
        for i, line in enumerate(text.split("\n"), 1):
            m = ROW.match(line)
            if not m:
                continue
            kind, name, fl, state = m.groups()
            name = name.replace("\\|", "|")
            target = (d + "/" + fl) if d else fl
            listed.add(target)
            if target not in names:
                res.f("%s:%d" % (rel, i), "Contents row points at a missing file: %s" % fl)
            if kind == "Automation":
                if name not in states:
                    res.f("%s:%d" % (rel, i), "automation '%s' is not in the states file" % name)
                else:
                    seen_states[name] = seen_states.get(name, 0) + 1
                    if states[name] != state:
                        res.f("%s:%d" % (rel, i), "state '%s' differs from states file '%s' for '%s'"
                              % (state, states[name], name))
            elif state != "n/a":
                res.f("%s:%d" % (rel, i), "non-automation row should have state n/a")
    for name in sorted(states):
        c = seen_states.get(name, 0)
        if c == 0:
            res.f("tools/state/automation_states.json", "'%s' has no README Contents row" % name)
        elif c > 1:
            res.f("tools/state/automation_states.json", "'%s' appears in %d README rows" % (name, c))
    # every generated slice must be listed somewhere
    for rel, _ in files:
        m = re.match(r"^(.+)/(%s)/[^/]+\.yaml$" % "|".join(SLICE_DIRS), rel)
        if m and not rel.startswith("tools/") and rel not in listed:
            res.f(rel, "slice file is not listed in any README Contents table")
    return n


# ------------------------------------------------------------------ (c) / (e)
def scan_leakss(rel, text, allow, res):
    n = 0
    for i, line in enumerate(text.split("\n"), 1):
        hit = (SECRET_KV.search(line) or AUTH_HDR.search(line) or JWT.search(line) or PRIVKEY.search(line))
        if hit and not allowed(rel, line, allow):
            res.f("%s:%d" % (rel, i), "possible un-redacted credential")
            n += 1
    if NETKEY_LIST.search(text):
        res.f(rel, "network_key given as a list of numbers")
        n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description="Validation and leak scan")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--states", default=None)
    ap.add_argument("--allowlist", default=None)
    ap.add_argument("--show-values", action="store_true", help="list inventory values (private repo only)")
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.repo)
    tools_dir = C.default_tools_dir()
    states_path = args.states or os.path.join(repo, "tools", "state", "automation_states.json")
    allow_path = args.allowlist or (os.path.join(repo, "tools", "leak_allowlist.txt")
                                    if os.path.isfile(os.path.join(repo, "tools", "leak_allowlist.txt"))
                                    else os.path.join(tools_dir, "leak_allowlist.txt"))
    res = Result()
    try:
        states = json.load(open(states_path, encoding="utf-8"))
    except (OSError, ValueError) as ex:
        print("FAIL: cannot read states file %s: %s" % (states_path, ex))
        return 1
    allow = load_allowlist(allow_path)

    files = []
    for rel, full in walk(repo):
        t = read_or_none(full)
        if t is not None:
            files.append((rel, t))
    extra_tools = []
    if not os.path.isdir(os.path.join(repo, "tools")):
        # script lives outside the repo being checked: scan it as well
        for rel, full in walk(tools_dir):
            t = read_or_none(full)
            if t is not None:
                extra_tools.append(("tools/" + rel, t))

    n_parse = check_parse(files + extra_tools, res)
    n_readme = check_readmes(repo, files, states, res)

    n_leaks = 0
    for rel, text in files + extra_tools:
        if rel == "tools/leak_allowlist.txt":
            continue
        n_leaks += scan_leakss(rel, text, allow, res)

    for rel, text in files + extra_tools:
        if rel.startswith("tools/") and not rel.endswith("README.md") and rel != "tools/leak_allowlist.txt":
            for i, line in enumerate(text.split("\n"), 1):
                if ABS_PATH.search(line):
                    res.f("%s:%d" % (rel, i), "absolute machine/session path in tools (use arguments)")

    # (d) inventory
    inv_tot = {"ipv4": 0, "mac": 0, "host": 0, "email": 0}
    inv_rows = []
    values = {}
    for rel, text in files:
        if rel.startswith("tools/"):
            continue
        c = {"ipv4": IPV4.findall(text), "mac": MAC.findall(text), "host": HOST.findall(text),
             "email": EMAIL.findall(text)}
        if any(c.values()):
            inv_rows.append((rel, {k: len(v) for k, v in c.items()}))
            for k, v in c.items():
                inv_tot[k] += len(v)
            values[rel] = c

    print("check.py - repo %s" % repo)
    print("  (a) YAML/JSON files parsed OK : %d" % n_parse)
    print("  (b) project READMEs checked   : %d" % n_readme)
    print("  (c) secret-scan findings      : %d (allowlist entries: %d)" % (n_leaks, len(allow)))
    print("  (d) inventory (informational) : ipv4=%d mac=%d hostname=%d email=%d in %d files"
          % (inv_tot["ipv4"], inv_tot["mac"], inv_tot["host"], inv_tot["email"], len(inv_rows)))
    for rel, c in inv_rows:
        print("      %-70s ipv4=%d mac=%d host=%d email=%d" % (rel, c["ipv4"], c["mac"], c["host"], c["email"]))
        if args.show_values:
            for k, v in values[rel].items():
                for x in sorted(set(v)):
                    print("          %s %s" % (k, x))
    if res.fail:
        print("\nFAILURES (%d):" % len(res.fail))
        for x in res.fail:
            print("  " + x)
        print("\nRESULT: FAIL")
        return 1
    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
