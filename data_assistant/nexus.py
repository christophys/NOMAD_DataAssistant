# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The NeXus application definitions (as shipped with pynxtools): template paths, their level (required,
recommended, optional) and their ``clean`` form (``/ENTRY[entry]/SAMPLE[sample]/name`` -> ``/entry/sample/name``)
by which the fields of the form find their place in any definition."""
from __future__ import annotations

import functools
import logging
import re

REQUIRED, RECOMMENDED, OPTIONAL = "required", "recommended", "optional"
_CONCEPT = re.compile(r"[A-Za-z_0-9]+\[([^\]]+)\]")


def clean(path):
    """``/ENTRY[entry]/USER[user]/name`` -> ``/entry/user/name`` (instance names, lower case, no attributes)."""
    p = _CONCEPT.sub(lambda m: m.group(1), str(path))
    return p.lower()


@functools.lru_cache(maxsize=64)
def template(nxdl):
    """{template path: level} of an application definition ({} if pynxtools does not know it)."""
    logging.disable(logging.WARNING)
    try:
        from pynxtools.dataconverter import helpers
        from pynxtools.dataconverter.template import Template
        root, _ = helpers.get_nxdl_root_and_path(nxdl)
        t = Template()
        helpers.generate_template_from_nxdl(root, t)
    except Exception:  # noqa: BLE001
        return {}
    finally:
        logging.disable(logging.NOTSET)
    out = {}
    for level, d in ((OPTIONAL, t.optional), (RECOMMENDED, t.recommended), (REQUIRED, t.required)):
        for k in d:
            out[k] = level
    return out


@functools.lru_cache(maxsize=64)
def clean_index(nxdl):
    """{clean path: (template path, level)} -- the first template path of each clean path."""
    out = {}
    for k, lev in template(nxdl).items():
        if "/@" in k:
            continue
        out.setdefault(clean(k), (k, lev))
    return out


def find(nxdl, candidates):
    """The template path of the first clean path of ``candidates`` that the definition has, or ''."""
    idx = clean_index(nxdl)
    for c in candidates:
        if c.lower() in idx:
            return idx[c.lower()][0]
    for c in candidates:                 # a field of a base class (NXuser, NXsample ...) of a group the definition has
        parent, _, last = c.rpartition("/")
        g = group(nxdl, parent)
        if g and parent.lower() != "/entry":
            return f"{g}/{last}"
    return ""


def group(nxdl, clean_group):
    """The template path of a group of the definition (by its clean path), also when only its children are in
    the template; '' if the definition does not have it."""
    cg = clean_group.lower().rstrip("/")
    idx = clean_index(nxdl)
    if cg in idx:
        return idx[cg][0]
    n = cg.count("/")
    for c, (tp, _lev) in idx.items():
        if c.startswith(cg + "/"):
            return "/".join(tp.split("/")[: n + 1])
    return ""


def level_of(nxdl, clean_path):
    hit = clean_index(nxdl).get(clean_path.lower())
    return hit[1] if hit else OPTIONAL


def eln_level(nxdl, eln_path):
    """Level of a field of an ELN file (``instrument/beam_incident/wavelength``) in the definition: the
    template path whose clean form ends with it (below /entry)."""
    p = "/entry/" + "/".join(s for s in eln_path.lower().split("/") if not s.startswith("@"))
    idx = clean_index(nxdl)
    if p in idx:
        return idx[p][1]
    p2 = re.sub(r"/(\w+?)_?\d+(?=/|$)", r"/\1", p)
    return idx.get(p2, (None, OPTIONAL))[1]


def required_fields(nxdl):
    """Required fields of the definition that describe the experiment (no data, no definition / versions):
    [(template path, clean path)]."""
    out = []
    for k, lev in template(nxdl).items():
        if lev != REQUIRED or "/@" in k:
            continue
        c = clean(k)
        if c.endswith(("/definition", "/data", "/default")) or "/data/" in c or re.search(r"/data\w*/", c) or \
                c.split("/")[-1] in ("data",) or "program_name" in c:
            continue
        out.append((k, c))
    return out


def instance(template_path, group, n):
    """The template path for the n-th instance (n >= 2) of a group: ``/ENTRY[entry]/USER[user]/name``, user, 2 ->
    ``/ENTRY[entry]/USER[user_2]/name``."""
    return re.sub(rf"\[{re.escape(group)}\]", f"[{group}_{n}]", template_path, count=1) if n > 1 else template_path
