# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Metadata of a data set of any technique: the fields of the form and the ELN file of the technique's reader.

A :class:`Profile` has the functions of :mod:`emingest.metadata` (``FIELDS``, ``check``, ``merge``, ``combine``,
``eln_data``, ``from_eln_data`` ...), so that the app of EMingest works with it unchanged.  For electron
microscopy the Data Assistant uses :mod:`emingest.metadata` itself.

The metadata (``meta``) has the sections of EMingest (``entry``, ``project``, ``sample``, ``instrument``, ``users``,
``tags``, ``source``) plus ``technique`` (the fields of the technique's ELN template: key = path in the ELN file,
segments joined by ``::``), ``nexus`` (required fields of the application definition that the template does not
have: key = template path) and ``links`` (NOMAD entries the data set refers to).

The ELN file (``eln_data(meta)``) is the file the technique's reader reads, with the common fields where the
technique wants them (:data:`data_assistant.techniques.COMMON`), plus a block ``data_assistant`` with the technique,
the definition, the form (to load it again) and ``nexus`` = {template path: value} that the converter writes into
the NeXus file when the reader did not (:mod:`data_assistant.convert`).
"""
from __future__ import annotations

import copy
import functools
import os
import re

import yaml

from emingest import metadata as emd
from emingest import richtext

from . import nexus
from . import techniques as tq

REQUIRED, RECOMMENDED, OPTIONAL = emd.REQUIRED, emd.RECOMMENDED, emd.OPTIONAL
SEP = "::"
SECTIONS = [("entry", "Experiment"), ("project", "Project"), ("sample", "Sample"), ("instrument", "Instrument")]
HTML_FIELDS = [("entry", "experiment_description", "Description of the experiment"),
               ("sample", "history", "Sample: history and preparation")]
USER_FIELDS = emd.USER_FIELDS
# (section, key, label, common key, help, type)
COMMON_FIELDS = [
    ("entry", "experiment_alias", "Title", "title", "short name of the experiment / measurement", "str"),
    ("entry", "start_time", "Start", "start_time", "start of the measurement (ISO 8601, with time zone)",
     "datetime"),
    ("entry", "end_time", "End", "end_time", "end of the measurement", "datetime"),
    ("entry", "identifier_experiment", "Experiment ID", "experiment_id", "e.g. the ID in your lab book / ELN",
     "str"),
    ("project", "name", "Project", "", "project the data belong to", "str"),
    ("sample", "name", "Sample name", "sample_name", "", "str"),
    ("sample", "identifier_sample", "Sample ID", "sample_id", "ID of the sample (lab ID, sample database)", "str"),
    ("sample", "chemical_formula", "Chemical formula", "chemical_formula", "Hill notation, e.g. O3SrTi", "str"),
    ("sample", "atom_types", "Elements", "atom_types", "comma-separated, e.g. Sr, Ti, O", "str"),
    ("sample", "is_simulation", "Simulated data", "", "the data are a simulation, not a measurement", "bool"),
    ("sample", "preparation_date", "Preparation date", "preparation_date", "when the sample was prepared",
     "datetime"),
    ("sample", "physical_form", "Physical form", "physical_form", "e.g. bulk, thin film, powder, crystal",
     "choice:|bulk|single crystal|thin_film|multi layer|powder|foil|flake|liquid|gas|other"),
    ("instrument", "name", "Instrument", "instrument_name", "name of the instrument in your lab", "str"),
    ("instrument", "location", "Location", "location", "lab / institute", "str"),
    ("instrument", "vendor", "Vendor", "vendor", "manufacturer of the instrument", "str"),
    ("instrument", "model", "Model", "model", "", "str"),
    ("instrument", "serial_number", "Serial number", "serial_number", "", "str"),
    ("instrument", "identifier", "Instrument ID", "", "persistent ID (e.g. the NOMAD entry of the instrument)",
     "str"),
]
OPEN_CHOICES = {"physical_form"}


def _filled(v):
    return emd._filled(v)


def split(key):
    return [int(s) if s.isdigit() else s for s in key.split(SEP)]


def get_path(d, path):
    cur = d
    for s in path:
        if isinstance(cur, dict) and s in cur:
            cur = cur[s]
        elif isinstance(cur, list) and isinstance(s, int) and s < len(cur):
            cur = cur[s]
        else:
            return None
    return cur


def set_path(d, path, value):
    cur = d
    for i, s in enumerate(path):
        last = i == len(path) - 1
        nxt = path[i + 1] if not last else None
        if isinstance(cur, list) and not isinstance(s, int):    # a list of groups: its first group
            if not cur or not isinstance(cur[0], dict):
                cur[:] = [{}]
            cur = cur[0]
        if isinstance(cur, list):
            while len(cur) <= s:
                cur.append({} if not isinstance(nxt, int) else [])
            if last:
                cur[s] = value
            else:
                if not isinstance(cur[s], (dict, list)):
                    cur[s] = [] if isinstance(nxt, int) else {}
                cur = cur[s]
        else:
            if last:
                cur[s] = value
            else:
                if not isinstance(cur.get(s), (dict, list)):
                    cur[s] = [] if isinstance(nxt, int) else {}
                cur = cur[s]


def flatten(d, prefix=()):
    """Leaves of an ELN file: [(path tuple, example value, unit)]; {value, unit} dicts are one leaf."""
    out = []
    if isinstance(d, dict):
        if "value" in d and set(d) <= {"value", "unit", "units"}:
            return [(prefix, d.get("value"), d.get("unit") or d.get("units") or "")]
        for k, v in d.items():
            out += flatten(v, prefix + (k,))
    elif isinstance(d, list) and d and all(isinstance(x, dict) for x in d):
        for i, x in enumerate(d[:1]):
            out += flatten(x, prefix + (i,))
    else:
        out.append((prefix, d, ""))
    return out


def _type(v, unit):
    if unit:
        return "float"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "float"
    if isinstance(v, list):
        return "list"
    return "str"


def _label(path):
    """Label of a field of the ELN template: its name with the name of its group (``Source probe · vendor``);
    ``device_information`` and the top group (shown as the section) are left out."""
    segs = [str(s) for s in path if not isinstance(s, int) and str(s) not in ("device_information",)]
    segs = segs[2:] if len(segs) > 3 else segs[1:] if len(segs) > 1 else segs
    words = [re.sub(r"(?<=[a-z])(?=[A-Z])", " ", x.replace("/@", " @")).replace("_", " ") for x in segs[-2:]]
    lab = " · ".join(words)
    return lab[:1].upper() + lab[1:]


def _conv(v, typ, unit=""):
    if typ == "bool":
        return bool(v) if not isinstance(v, str) else v.strip().lower() in ("1", "true", "yes", "y")
    if typ == "float":
        try:
            f = float(str(v).replace(",", "."))
        except (TypeError, ValueError):
            return str(v)
        f = int(f) if f.is_integer() and not unit and "." not in str(v) else f
        return {"value": f, "unit": unit} if unit else f
    if typ == "list":
        if isinstance(v, list):
            return v
        return [x.strip() for x in str(v).split(",") if x.strip()]
    return str(v)


class Profile:
    """The fields of the form and the ELN file for one technique and definition."""
    REQUIRED, RECOMMENDED, OPTIONAL = REQUIRED, RECOMMENDED, OPTIONAL
    SECTIONS = SECTIONS
    HTML_FIELDS = HTML_FIELDS
    USER_FIELDS = USER_FIELDS
    OPEN_CHOICES = OPEN_CHOICES

    def __init__(self, technique="generic", nxdl=""):
        self.tech = tq.get(technique)
        self.nxdl = nxdl or self.tech.default_nxdl
        self._build()

    # ------------------------------------------------------------------ fields
    def _build(self):
        t, nx = self.tech, self.nxdl
        self.common = {}                  # (sec, key) -> common key
        fields = []
        for sec, key, label, ck, helptext, typ in COMMON_FIELDS:
            if ck and t.common_path(ck) == "" and not tq.NEXUS.get(ck) and ck not in ("location",):
                continue
            lev = OPTIONAL
            if ck:
                tp = nexus.find(nx, tq.NEXUS.get(ck, []))
                lev = nexus.template(nx).get(tp, OPTIONAL) if tp else OPTIONAL
                self.common[(sec, key)] = ck
            if (sec, key) == ("entry", "start_time"):
                lev = REQUIRED                 # NOMAD needs a date in any case
            if (sec, key) == ("entry", "experiment_alias") and lev == OPTIONAL:
                lev = RECOMMENDED
            if (sec, key) == ("sample", "name") and lev == OPTIONAL:
                lev = RECOMMENDED
            fields.append((sec, key, label, lev, typ, helptext))
        self.common_fields = fields
        # technique fields: the ELN template of the plugin, without the common fields and the users
        self.tfields = []                   # dict(key, path, label, level, type, unit, example, group)
        tpl = self.template()
        skip = {tuple(t.common_path(c).split("/")) for c in tq.COMMON if t.common_path(c)}
        for path, ex, unit in flatten(tpl):
            if not path or path[0] in ("user", "User", "users", "citeID", "data_assistant", "workflow"):
                continue
            if tuple(path) in skip or tuple(str(p) for p in path) in skip:
                continue
            key = SEP.join(str(p) for p in path)
            eln_path = "/".join(str(p) for p in path if not isinstance(p, int))
            lev = nexus.eln_level(nx, eln_path)
            typ = _type(ex, unit)
            self.tfields.append(dict(key=key, path=path, label=_label(path), level=lev, type=typ, unit=unit,
                                     example=ex, group=" / ".join(str(p) for p in path[:2] if not isinstance(p, int))
                                     if len(path) > 2 else str(path[0]) if len(path) > 1 else "general"))
        # defaults that are not in the template
        have = {f["key"] for f in self.tfields}
        for p, v in t.defaults.items():
            key = p.replace("/", SEP)
            if key not in have:
                self.tfields.append(dict(key=key, path=tuple(p.split("/")), label=_label(tuple(p.split("/"))),
                                         level=OPTIONAL, type=_type(v, ""), unit="", example=v,
                                         group=p.split("/")[0] if "/" in p else "general"))
        # required fields of the definition that neither the common fields nor the template provide
        covered = {nexus.find(nx, tq.NEXUS.get(c, [])) for c in tq.NEXUS}
        tcov = {"/entry/" + "/".join(str(s) for s in f["path"] if not isinstance(s, int)).lower()
                for f in self.tfields}
        self.nfields = []
        for tp, c in nexus.required_fields(nx):
            if tp in covered or c in tcov or "/user" in c:
                continue
            self.nfields.append(dict(key=tp, label=_label(tuple(c.strip("/").split("/")[1:])) + " (" +
                                     c.replace("/entry/", "") + ")", level=REQUIRED, type="str", unit="",
                                     example="", group=f"other fields required by {nx}"))
        tf = [("technique", f["key"], f["label"], f["level"], f["type"], f.get("unit") or "") for f in self.tfields]
        nf = [("nexus", f["key"], f["label"], f["level"], f["type"], "") for f in self.nfields]
        self.FIELDS = fields + tf + nf

    @functools.lru_cache(maxsize=4)
    def _template_cached(self, path):
        if not path or not os.path.isfile(path):
            return {}
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def template(self):
        """The ELN template of the technique (lists of groups with their first group only)."""
        def first(d):
            if isinstance(d, dict):
                return {k: first(v) for k, v in d.items()}
            if isinstance(d, list) and d and all(isinstance(x, dict) for x in d):
                return [first(d[0])]
            return d
        return first(copy.deepcopy(self._template_cached(self.tech.template_for(self.nxdl))))

    def field(self, sec, key):
        for f in (self.tfields if sec == "technique" else self.nfields if sec == "nexus" else []):
            if f["key"] == key:
                return f
        return None

    def _fill(self, v):
        if isinstance(v, str):
            return v.replace("{nxdl}", self.nxdl).replace("{technique}", tq.SPM_TECHNIQUE.get(self.nxdl, ""))
        return v

    # ------------------------------------------------------------------ the md API of EMingest
    def empty(self):
        m = {"entry": {}, "project": {}, "sample": {"is_simulation": False}, "instrument": {}, "technique": {},
             "nexus": {}, "users": [{}], "tags": [], "source": {}, "links": [], "steps": []}
        for sec, key, _l in HTML_FIELDS:
            m[sec][key] = ""
        for p, v in self.tech.defaults.items():
            v = self._fill(v)
            m["technique"][p.replace("/", SEP)] = ", ".join(map(str, v)) if isinstance(v, list) else v
        return m

    def check(self, meta):
        """(missing required, missing recommended): labels.  Fields of the technique count as recommended
        (many of them come from the data files)."""
        req, rec = [], []
        for sec, key, label, level, typ, _h in self.common_fields:
            if level == OPTIONAL or typ == "bool" or key == "atom_types":
                continue
            v = (meta.get(sec) or {}).get(key)
            if key == "chemical_formula":
                if level != OPTIONAL and not (_filled(v) or _filled((meta.get("sample") or {}).get("atom_types"))):
                    (req if level == REQUIRED else rec).append("chemical formula or elements")
                continue
            if not _filled(v):
                (req if level == REQUIRED else rec).append(label)
        miss = [f["label"] for f in self.tfields + self.nfields if f["level"] == REQUIRED and f["type"] != "bool"
                and not _filled((meta.get("technique" if f in self.tfields else "nexus") or {}).get(f["key"]))]
        if miss:
            rec.append(f"{len(miss)} field(s) of {self.nxdl} (if the data files do not give them)")
        users = [u for u in meta.get("users") or [] if _filled(u.get("name"))]
        if not users:
            rec.append("user name")
        elif not any(_filled(u.get("orcid")) for u in users):
            rec.append("ORCID of a user")
        if not richtext.to_text((meta.get("entry") or {}).get("experiment_description", "")).strip():
            rec.append("description")
        return req, rec

    def merge(self, meta, other, overwrite=False):
        out = emd.merge(meta, other, overwrite=overwrite)
        for sec in ("technique", "nexus"):
            for k, v in (other.get(sec) or {}).items():
                if _filled(v) and (overwrite or not _filled((out.get(sec) or {}).get(k))):
                    out.setdefault(sec, {})[k] = v
        links = list(out.get("links") or [])
        for x in other.get("links") or []:
            if x not in links:
                links.append(x)
        out["links"] = links
        if other.get("steps") and (overwrite or not out.get("steps")):
            out["steps"] = copy.deepcopy(other["steps"])
        return out

    def combine(self, records):
        merged, conflicts = emd.combine(records)
        merged = self.merge(self.empty(), merged)
        for sec in ("technique", "nexus"):
            keys = []
            for r in records:
                keys += [k for k in (r.get(sec) or {}) if k not in keys]
            for k in keys:
                vals = [v for v in ((r.get(sec) or {}).get(k) for r in records) if _filled(v)]
                if not vals:
                    continue
                if len({emd._norm(v) for v in vals}) > 1:
                    conflicts.append((sec, k))
                    merged[sec].pop(k, None)
                else:
                    merged[sec][k] = vals[0]
        return merged, conflicts

    def from_file_hints(self, infos):
        m = emd.from_file_hints(infos)
        ins = m.get("instrument") or {}
        m["instrument"] = {k: v for k, v in ins.items() if k in ("vendor", "model")}
        for i in infos:
            for k, v in (i.get("meta_form") or {}).items():       # metadata read by the inspection
                sec, key = k.split(".", 1)
                if _filled(v) and not _filled(m.setdefault(sec, {}).get(key)):
                    m[sec][key] = v
        return m

    def atom_types_of(self, meta):
        return emd.atom_types_of(meta)

    # ------------------------------------------------------------------ the ELN file of the reader
    def nexus_values(self, meta):
        """{template path: value} of the common fields (and of the ``nexus`` section) for the definition."""
        nx, out = self.nxdl, {}
        e, s, ins = (meta.get(k) or {} for k in ("entry", "sample", "instrument"))
        vals = {"title": e.get("experiment_alias"), "start_time": emd.to_iso(e.get("start_time")),
                "end_time": emd.to_iso(e.get("end_time")),
                "description": richtext.to_text(e.get("experiment_description", "")).strip(),
                "experiment_id": e.get("identifier_experiment"), "sample_name": s.get("name"),
                "sample_id": s.get("identifier_sample"), "chemical_formula": s.get("chemical_formula"),
                "atom_types": ", ".join(emd.atom_types_of(meta)),
                "sample_description": richtext.to_text(s.get("history", "")).strip(),
                "preparation_date": emd.to_iso(s.get("preparation_date")), "physical_form": s.get("physical_form"),
                "instrument_name": ins.get("name"), "vendor": ins.get("vendor"), "model": ins.get("model"),
                "serial_number": ins.get("serial_number"), "location": ins.get("location")}
        for k, v in vals.items():
            tp = nexus.find(nx, tq.NEXUS.get(k, [])) or tq.NEXUS_DEFAULT.get(k, "")
            if tp and _filled(v):
                out[tp] = str(v)
        sim = bool(s.get("is_simulation"))
        for c in tq.NEXUS["is_simulation"]:            # every group that wants it (sample and specimen)
            tp = nexus.find(nx, [c])
            if tp and tp in nexus.template(nx):
                out[tp] = sim
        users = [u for u in meta.get("users") or [] if _filled(u.get("name"))]
        for i, u in enumerate(users, 1):
            for k, nk in tq.USER_NEXUS.items():
                grp_path = nexus.group(nx, "/entry/user") or nexus.group(nx, "/entry/userid") or tq.USER_DEFAULT
                tp = nexus.find(nx, [f"/entry/user/{nk}", f"/entry/userid/{nk}"])
                tp = tp if tp.startswith(grp_path + "/") else f"{grp_path}/{nk}"
                if not tp or not _filled(u.get(k)):
                    continue
                grp = grp_path.rsplit("[", 1)[-1].rstrip("]") if "[" in grp_path else "user"
                key = nexus.instance(tp, grp, i)
                val = emd.norm_orcid(u[k]) or u[k] if k == "orcid" else u[k]
                out[key] = str(val)
                if k == "orcid":
                    out[key + "/@type"] = "ORCID"
        for k, v in (meta.get("nexus") or {}).items():
            if _filled(v):
                out[k] = v
        return out

    def eln_data(self, meta):
        t = self.tech
        d = self.template()
        # the template's example values are only examples: keep its structure, not its values
        for path, _ex, _u in flatten(d):
            if path:
                set_path(d, list(path), None)
        e, s, ins = (meta.get(k) or {} for k in ("entry", "sample", "instrument"))
        nv = self.nexus_values(meta)
        common_vals = {"title": e.get("experiment_alias"), "start_time": emd.to_iso(e.get("start_time")),
                       "end_time": emd.to_iso(e.get("end_time")),
                       "description": richtext.to_text(e.get("experiment_description", "")).strip(),
                       "experiment_id": e.get("identifier_experiment"), "sample_name": s.get("name"),
                       "sample_id": s.get("identifier_sample"), "chemical_formula": s.get("chemical_formula"),
                       "atom_types": ", ".join(emd.atom_types_of(meta)),
                       "sample_description": richtext.to_text(s.get("history", "")).strip(),
                       "preparation_date": emd.to_iso(s.get("preparation_date")),
                       "physical_form": s.get("physical_form"), "instrument_name": ins.get("name"),
                       "vendor": ins.get("vendor"), "model": ins.get("model"),
                       "serial_number": ins.get("serial_number"), "location": ins.get("location"),
                       "is_simulation": bool(s.get("is_simulation"))}
        for k, v in common_vals.items():
            p = t.common_path(k)
            if p and (_filled(v) or k == "is_simulation"):
                if k == "experiment_id" and t.id == "apm":
                    try:
                        v = int(v)
                    except (TypeError, ValueError):
                        continue
                set_path(d, p.split("/"), v)
        tv = meta.get("technique") or {}
        for f in self.tfields:
            v = tv.get(f["key"])
            if _filled(v):
                set_path(d, list(f["path"]), _conv(self._fill(v), f["type"], f.get("unit")))
        users = [u for u in meta.get("users") or [] if any(_filled(x) for x in u.values())]
        up = t.common_path("users")
        if users and t.users != "none" and up:
            def conv(u):
                o = {}
                for k in ("name", "affiliation", "address", "email", "orcid", "role"):
                    if _filled(u.get(k)):
                        val = emd.norm_orcid(u[k]) or u[k] if k == "orcid" else u[k]
                        o[t.user_key(k)] = str(val)
                if "orcid" in u and t.user_key("orcid") == "identifierNAME[identifier]" and _filled(u.get("orcid")):
                    o["identifierNAME[identifier]/@type"] = "ORCID"
                return o
            if t.users == "list":
                d[up] = [conv(u) for u in users]
            elif t.users == "columns":
                cols = {}
                for u in users:
                    for k, v in conv(u).items():
                        cols.setdefault(k, []).append(v)
                d[up] = cols
            else:
                d[up] = conv(users[0])
        else:
            d.pop("user", None)
            d.pop("User", None)
        d = _prune(d) or {}
        d["data_assistant"] = {"technique": t.id, "nxdl": self.nxdl, "nexus": nv,
                               "form": _plain(meta), "links": list(meta.get("links") or [])}
        return d

    def write_eln_data(self, meta, path):
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(self.eln_data(meta), f, sort_keys=False, allow_unicode=True)
        return path

    def from_eln_data(self, d):
        d = d or {}
        da = d.get("data_assistant") or {}
        if isinstance(da.get("form"), dict):
            m = self.empty()
            m = self.merge(m, da["form"], overwrite=True)
            for sec in ("entry", "sample", "instrument", "project"):
                for k, v in (da["form"].get(sec) or {}).items():
                    m.setdefault(sec, {})[k] = v
            return m
        m = emd.from_eln_data(d) if "entry" in d and self.tech.id != "apm" else self.empty()
        m = self.merge(self.empty(), m)
        t = self.tech
        back = {"title": ("entry", "experiment_alias"), "start_time": ("entry", "start_time"),
                "end_time": ("entry", "end_time"), "experiment_id": ("entry", "identifier_experiment"),
                "sample_name": ("sample", "name"), "sample_id": ("sample", "identifier_sample"),
                "chemical_formula": ("sample", "chemical_formula"), "atom_types": ("sample", "atom_types"),
                "preparation_date": ("sample", "preparation_date"), "physical_form": ("sample", "physical_form"),
                "instrument_name": ("instrument", "name"), "vendor": ("instrument", "vendor"),
                "model": ("instrument", "model"), "serial_number": ("instrument", "serial_number"),
                "location": ("instrument", "location")}
        for ck, (sec, key) in back.items():
            p = t.common_path(ck)
            v = get_path(d, p.split("/")) if p else None
            if _filled(v) and not isinstance(v, (dict, list)):
                m[sec][key] = str(v)
        for ck, (sec, key) in (("description", ("entry", "experiment_description")),
                               ("sample_description", ("sample", "history"))):
            p = t.common_path(ck)
            v = get_path(d, p.split("/")) if p else None
            if _filled(v) and isinstance(v, str):
                m[sec][key] = v if "<" in v else richtext.from_text(v)
        for f in self.tfields:
            v = get_path(d, list(f["path"]))
            if isinstance(v, dict) and "value" in v:
                v = v["value"]
            if _filled(v):
                m["technique"][f["key"]] = ", ".join(map(str, v)) if isinstance(v, list) else v
        up = t.common_path("users")
        u = d.get(up) if up else None
        inv = {t.user_key(k): k for k in ("name", "affiliation", "address", "email", "orcid", "role")}
        users = []
        if isinstance(u, dict) and u and all(isinstance(x, list) for x in u.values()):
            n = max(len(x) for x in u.values())
            users = [{inv.get(k, k): str(v[i]) for k, v in u.items() if i < len(v) and v[i]} for i in range(n)]
        elif isinstance(u, dict):
            users = [{inv.get(k, k): str(v) for k, v in u.items() if v and k in inv}]
        elif isinstance(u, list):
            users = [{inv.get(k, k): str(v) for k, v in x.items() if v and k in inv} for x in u if isinstance(x, dict)]
        users = [x for x in users if x]
        if users:
            m["users"] = users
        return m

    def from_nexus(self, path):
        return from_nexus(path)

    from_nxem = from_nexus


def _plain(o):
    if isinstance(o, dict):
        return {str(k): _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    if isinstance(o, (str, int, float, bool)) or o is None:
        return o
    return str(o)


def _prune(d):
    """Without the empty leaves and groups (the template's structure without values)."""
    if isinstance(d, dict):
        out = {k: _prune(v) for k, v in d.items()}
        out = {k: v for k, v in out.items() if v not in (None, "", {}, [])}
        return out or None
    if isinstance(d, list):
        out = [_prune(v) for v in d]
        out = [v for v in out if v not in (None, "", {}, [])]
        return out or None
    return d


def from_nexus(path):
    """Metadata from a NeXus file of any definition (title, times, description, sample, users, instrument);
    NXem files: :func:`emingest.metadata.from_nxem` (all its fields)."""
    import h5py

    def txt(v):
        if hasattr(v, "decode"):
            v = v.decode()
        if hasattr(v, "tolist"):
            v = v.tolist()
        if isinstance(v, bytes):
            v = v.decode()
        return ", ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else v

    m = {"entry": {}, "project": {}, "sample": {}, "instrument": {}, "technique": {}, "nexus": {}, "users": [{}],
         "tags": [], "source": {}, "links": []}
    with h5py.File(path, "r") as f:
        entries = [k for k in f if isinstance(f[k], h5py.Group) and f[k].attrs.get("NX_class") in
                   (b"NXentry", "NXentry")]
        if not entries:
            return m
        e = f[entries[0]]
        dfn = txt(e["definition"][()]) if "definition" in e else ""
        if dfn == "NXem":
            r = emd.from_nxem(path)
            r.update({k: m[k] for k in ("technique", "nexus", "links")})
            return r
        flat = {}

        def visit(name, obj):
            if isinstance(obj, h5py.Dataset) and obj.size < 50 and obj.dtype.kind in "SOUifb":
                flat["/entry/" + name.lower()] = txt(obj[()])
        e.visititems(visit)

        def first(cands):
            for c in cands:
                for k, v in flat.items():
                    if re.sub(r"_?\d+(?=/|$)", "", k) == c and str(v).strip():
                        return str(v)
            return ""
        for sec, key, _l, ck, _h, _t in COMMON_FIELDS:
            if ck and tq.NEXUS.get(ck):
                v = first(tq.NEXUS[ck])
                if v:
                    m[sec][key] = v
        if "start_time" in e:
            m["entry"]["start_time"] = str(txt(e["start_time"][()]))
        d = first(["/entry/experiment_description"])
        if d:
            m["entry"]["experiment_description"] = richtext.from_text(d)
        users = []
        for k in e:
            g = e[k]
            if isinstance(g, h5py.Group) and g.attrs.get("NX_class") in (b"NXuser", "NXuser"):
                u = {kk: str(txt(g[kk][()])) for kk in ("name", "affiliation", "email", "address", "role") if kk in g}
                for kk in g:
                    if kk.lower() in ("orcid", "identifier", "identifier_orcid") and isinstance(g[kk], h5py.Dataset):
                        u["orcid"] = emd.norm_orcid(str(txt(g[kk][()]))) or str(txt(g[kk][()]))
                if u:
                    users.append(u)
        m["users"] = users or [{}]
        m["source"]["definition"] = dfn
    return m


@functools.lru_cache(maxsize=64)
def profile(technique, nxdl=""):
    """The Profile of a technique (cached; for EM: :mod:`emingest.metadata`)."""
    if technique == "em":
        return emd
    return Profile(technique, nxdl)
