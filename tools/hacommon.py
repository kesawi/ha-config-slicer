# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers for the refresh toolchain (stdlib + PyYAML only).

The other scripts load this file by path (see _load_common in each script) so they keep
working under `python3 -I`, which does not put the script directory on sys.path.
"""
import os
import re
import sys

import yaml

HASH_PREFIX = re.compile(r"^[0-9a-f]{8}-")


# ------------------------------------------------------------------ YAML
class TolerantLoader(yaml.SafeLoader):
    """SafeLoader that accepts any custom tag (!secret, !include, !input, ...)."""


def _any_tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


TolerantLoader.add_multi_constructor("!", _any_tag)


def ha_load(text):
    return yaml.load(text, Loader=TolerantLoader)


def ha_load_all(text):
    return list(yaml.load_all(text, Loader=TolerantLoader))


# ------------------------------------------------------------------ text helpers
def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower())
    return s.strip("-")


def read_text(path):
    with open(path, encoding="utf-8") as fh:  # universal newlines: CRLF -> LF
        return fh.read()


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def first_para(s, n=230):
    if not s:
        return ""
    s = str(s).strip().split("\n\n")[0]
    s = re.sub(r"\s+", " ", s)
    if len(s) > n:
        s = s[:n].rsplit(" ", 1)[0] + "..."
    return s.replace("|", "/")


# ------------------------------------------------------------------ uploaded file discovery
def strip_hash(name):
    return HASH_PREFIX.sub("", name, count=1)


def find_source(src_dir, name, contains=None):
    """Return the newest file in src_dir whose name (minus an 8-hex-char upload prefix)
    equals `name`. `contains` (regex, MULTILINE) disambiguates files that share a name."""
    cands = []
    for fn in os.listdir(src_dir):
        p = os.path.join(src_dir, fn)
        if not os.path.isfile(p) or strip_hash(fn) != name:
            continue
        if contains:
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    head = fh.read(200000)
            except OSError:
                continue
            if not re.search(contains, head, re.M):
                continue
        cands.append((os.path.getmtime(p), fn, p))
    if not cands:
        return None
    cands.sort()
    return cands[-1][2]


# ------------------------------------------------------------------ redaction
def load_rules(path):
    data = yaml.safe_load(open(path, encoding="utf-8"))
    rules = []
    for r in data["rules"]:
        flags = re.M
        if "i" in r.get("flags", ""):
            flags |= re.I
        rules.append((r["name"], re.compile(r["pattern"], flags), r["replace"]))
    return rules


def redact(text, rel, rules, hits):
    """Apply rules in order. hits gets (rel, lineno, rule_name) once per rule per line
    (never the value). Put multi-line rules last so line numbers stay meaningful."""
    seen = set()
    for name, rx, rep in rules:
        before = text

        def sub(m, name=name, rep=rep, before=before):
            seen.add((rel, before.count("\n", 0, m.start()) + 1, name))
            return m.expand(rep)

        text = rx.sub(sub, before)
    hits.extend(sorted(seen, key=lambda h: (h[1], h[2])))
    return text


def default_tools_dir():
    return os.path.dirname(os.path.abspath(__file__))
