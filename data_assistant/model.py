# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The metadata of a data set with any number of samples and instruments (each instrument with its technique,
NeXus definition, data files, fields of the technique and custom fields).

``meta`` has the sections of EMingest (``entry``, ``project``, ``users``, ``tags``, ``source``), the ELN parts of
the Data Assistant (``links``, ``steps``) and

* ``samples``: [dict(name, identifier_sample, chemical_formula, atom_types, is_simulation, preparation_date,
  physical_form, sample_type, sample_type_iri, material_state, material_state_iri, history, link, parents,
  custom)] -- ``link``: an existing NOMAD sample entry used instead of a new one; ``parents``: parent sample entries;
* ``instruments``: [dict(technique, nxdl, method, method_iri, instrument_type, instrument_type_iri, name,
  location, vendor, model, serial_number, identifier, link, fields, custom, files, files_manual, sample)] --
  ``technique``: a pynxtools technique of :mod:`data_assistant.techniques` or ``custom`` (``method`` / IRI from
  CHAMEO, optionally converted with the generic MultiFormatReader to ``nxdl``); ``fields``: the fields of the
  technique (key -> value); ``custom``: [dict(name, value, unit, iri)]; ``files``: the data files of tab 1 it
  measured; ``sample``: index of its sample.

For the functions of EMingest the first sample and instrument are also ``sample`` / ``instrument`` and the fields
of the first instrument ``technique`` (*mirrors*); :func:`normalize` takes changes of the mirrors into the lists.
:class:`CompositeProfile` has the functions of :mod:`emingest.metadata` for such metadata.
"""
from __future__ import annotations

import copy

from emingest import metadata as emd
from emingest import richtext

from . import techniques as tq

REQUIRED, RECOMMENDED, OPTIONAL = emd.REQUIRED, emd.RECOMMENDED, emd.OPTIONAL
SAMPLE_KEYS = ["name", "identifier_sample", "chemical_formula", "atom_types", "is_simulation", "preparation_date",
               "physical_form", "sample_type", "sample_type_iri", "material_state", "material_state_iri", "history"]
INSTRUMENT_KEYS = ["name", "location", "vendor", "model", "serial_number", "identifier"]
EM_COMMON = set(INSTRUMENT_KEYS)
CUSTOM = "custom"


def _filled(v):
    return emd._filled(v)


def new_sample(**kw):
    s = {k: "" for k in SAMPLE_KEYS}
    s.update(is_simulation=False, link=None, parents=[], custom=[])
    s.update({k: v for k, v in kw.items() if v is not None})
    return s


def new_instrument(technique="generic", nxdl="", **kw):
    t = tq.TECHNIQUES.get(technique)
    i = {k: "" for k in INSTRUMENT_KEYS}
    i.update(technique=technique, nxdl=nxdl or (t.default_nxdl if t else ""), method="", method_iri="",
             instrument_type="", instrument_type_iri="", link=None, fields={}, custom=[], files=[],
             files_manual=False, sample=0)
    if t:
        from . import ontology
        term = ontology.technique_term(technique, i["nxdl"])
        i["method"] = t.label.split(" (")[0] if not term else term["label"]
        i["method_iri"] = term["iri"] if term else ""
        from . import profile as dprof
        if technique != "em":
            i["fields"] = dict(dprof.profile(technique, i["nxdl"]).empty()["technique"])
    i.update({k: v for k, v in kw.items() if v is not None})
    return i


def em_fields():
    """Fields of an EM instrument (EMingest's): [(key, label, level, type, help)] -- instrument fields beyond the
    common ones, and the EM sample fields (key ``sample::<key>``)."""
    out = []
    common_sample = set(SAMPLE_KEYS)
    for sec, key, label, level, typ, helptext in emd.FIELDS:
        if sec == "instrument" and key not in EM_COMMON:
            out.append((key, label, level, typ, helptext))
        elif sec == "sample" and key not in common_sample:
            out.append((f"sample::{key}", f"Sample: {label}", level, typ, helptext))
    return out


def legacy_to_lists(m):
    """Metadata of one sample / instrument (EMingest, Data Assistant 0.1, a template) -> lists."""
    m = copy.deepcopy(m or {})
    src = m.get("source") or {}
    if "samples" not in m:
        s = m.get("sample") or {}
        m["samples"] = [new_sample(**{k: v for k, v in s.items() if k in SAMPLE_KEYS or k == "components"})] \
            if any(_filled(v) for k, v in s.items() if k != "is_simulation") else []
    if "instruments" not in m:
        ins = m.get("instrument") or {}
        tf = m.get("technique") or {}
        tech = src.get("technique") or ""
        if not tech and any(k in ins for k in ("voltage_kV", "emitter_type", "type")):
            tech = "em"
        if any(_filled(v) for v in ins.values()) or any(_filled(v) for v in tf.values()) or tech:
            tech = tech if tech in tq.TECHNIQUES else "generic"
            i = new_instrument(tech, src.get("definition") or "")
            for k in INSTRUMENT_KEYS:
                if _filled(ins.get(k)):
                    i[k] = ins[k]
            if tech == "em":
                i["fields"].update({k: v for k, v in ins.items() if k not in EM_COMMON and _filled(v)})
                i["fields"].update({f"sample::{k}": v for k, v in (m.get("sample") or {}).items()
                                    if k not in SAMPLE_KEYS and k != "components" and _filled(v)})
            i["fields"].update({k: v for k, v in tf.items() if _filled(v)})
            m["instruments"] = [i]
        else:
            m["instruments"] = []
    return m


def mirrors(m):
    """``sample`` / ``instrument`` / ``technique`` from the first sample and instrument."""
    s = m["samples"][0] if m.get("samples") else new_sample()
    m["sample"] = {k: s.get(k) for k in SAMPLE_KEYS}
    if s.get("components"):
        m["sample"]["components"] = s["components"]
    i = m["instruments"][0] if m.get("instruments") else None
    m["instrument"] = {k: (i or {}).get(k, "") for k in INSTRUMENT_KEYS}
    if i and i.get("technique") == "em":
        m["instrument"].update({k: v for k, v in i["fields"].items() if "::" not in k})
        m["sample"].update({k[8:]: v for k, v in i["fields"].items() if k.startswith("sample::")})
    m["technique"] = dict(i["fields"]) if i and i.get("technique") != "em" else {}
    return m


def normalize(m):
    """Lists from ``m`` (legacy metadata included), with the changes of its mirrors taken over."""
    m = legacy_to_lists(m)
    for sec, lst, keys in (("sample", "samples", SAMPLE_KEYS), ("instrument", "instruments", INSTRUMENT_KEYS)):
        mir = m.get(sec) or {}
        if not mir:
            continue
        if not m[lst] and any(_filled(v) for k, v in mir.items() if k in keys and k != "is_simulation"):
            m[lst].append(new_sample() if lst == "samples" else new_instrument("generic"))
        if not m[lst]:
            continue
        tgt = m[lst][0]
        for k, v in mir.items():
            if k in keys or (sec == "sample" and k == "components"):
                if tgt.get(k) != v and v is not None:
                    tgt[k] = v
            elif sec == "instrument" and tgt.get("technique") == "em" and tgt["fields"].get(k) != v and v is not None:
                tgt["fields"][k] = v
            elif sec == "sample" and m["instruments"] and m["instruments"][0].get("technique") == "em" and \
                    v is not None and m["instruments"][0]["fields"].get(f"sample::{k}") != v:
                m["instruments"][0]["fields"][f"sample::{k}"] = v
    if m["instruments"] and m.get("technique") and m["instruments"][0].get("technique") != "em":
        for k, v in m["technique"].items():
            if m["instruments"][0]["fields"].get(k) != v and v is not None:
                m["instruments"][0]["fields"][k] = v
    for i in m["instruments"]:
        i.setdefault("fields", {})
        i.setdefault("custom", [])
        i.setdefault("files", [])
    return mirrors(m)


def sample_of(m, i):
    ins = m["instruments"][i] if 0 <= i < len(m.get("instruments") or []) else {}
    k = int(ins.get("sample") or 0) if str(ins.get("sample", "")).lstrip("-").isdigit() else 0
    ss = m.get("samples") or []
    return ss[k] if 0 <= k < len(ss) else (ss[0] if ss else new_sample())


def card_meta(m, i):
    """The metadata of one instrument (with its sample) in the form of its technique's profile (for its
    eln_data.yaml and its NeXus files)."""
    ins = m["instruments"][i]
    s = sample_of(m, i)
    tech = ins.get("technique") or "generic"
    base = {k: copy.deepcopy(m.get(k)) for k in ("entry", "project", "users", "tags", "source", "links", "steps")}
    base["source"] = dict(base.get("source") or {}, technique=tech, definition=ins.get("nxdl") or "")
    if tech == "em":
        out = emd.empty()
        out.update({k: v for k, v in base.items() if v is not None})
        out["sample"].update({k: v for k, v in s.items() if k in out["sample"] or k in ("components",)})
        out["sample"].update({k[8:]: v for k, v in ins["fields"].items() if k.startswith("sample::")})
        out["instrument"].update({k: ins.get(k, "") for k in INSTRUMENT_KEYS})
        out["instrument"].update({k: v for k, v in ins["fields"].items() if "::" not in k})
        return out
    out = dict(base)
    out["sample"] = {k: s.get(k) for k in SAMPLE_KEYS}
    out["instrument"] = {k: ins.get(k, "") for k in INSTRUMENT_KEYS}
    out["technique"] = dict(ins.get("fields") or {})
    out["nexus"] = {}
    return out


def card_profile(ins):
    from . import profile as dprof
    tech = ins.get("technique") or "generic"
    if tech == CUSTOM:
        return dprof.profile("generic", ins.get("nxdl") or "NXsensor_scan") if ins.get("nxdl") else None
    return dprof.profile(tech, ins.get("nxdl") or "")


def card_label(ins, n=None):
    t = tq.TECHNIQUES.get(ins.get("technique"))
    what = ins.get("method") if ins.get("technique") == CUSTOM or not t else t.label.split(" (")[0]
    lab = ins.get("name") or ins.get("instrument_type") or what or "instrument"
    return (f"Instrument {n}: " if n else "") + lab + (f" ({ins['nxdl']})" if ins.get("nxdl") else "")


def converts(ins):
    """The instrument's files are converted to NeXus (a pynxtools technique, or custom with a definition)."""
    return ins.get("technique") in tq.TECHNIQUES or (ins.get("technique") == CUSTOM and bool(ins.get("nxdl")))


def converter_args(ins):
    """(technique, nxdl) of the conversion of the instrument's files."""
    if ins.get("technique") == CUSTOM:
        return "generic", ins.get("nxdl") or ""
    return ins.get("technique") or "generic", ins.get("nxdl") or ""


class CompositeProfile:
    """The functions of :mod:`emingest.metadata` for metadata with samples and instruments (see the module)."""
    REQUIRED, RECOMMENDED, OPTIONAL = REQUIRED, RECOMMENDED, OPTIONAL
    SECTIONS = [("entry", "Experiment"), ("project", "Project")]
    HTML_FIELDS = [("entry", "experiment_description", "Description of the experiment")]
    USER_FIELDS = emd.USER_FIELDS
    OPEN_CHOICES = set()

    def __init__(self):
        from . import profile as dprof
        self.FIELDS = [f for f in dprof.Profile("generic").FIELDS if f[0] in ("entry", "project", "sample",
                                                                                "instrument")]
        self.tech = tq.get("generic")
        self.nxdl = ""

    def empty(self):
        m = {"entry": {"experiment_description": ""}, "project": {}, "users": [{}], "tags": [], "source": {},
             "links": [], "steps": [], "samples": [], "instruments": [], "nexus": {}}
        return mirrors(m)

    def check(self, meta):
        m = normalize(meta)
        req, rec = [], []
        e = m.get("entry") or {}
        if not _filled(e.get("start_time")):
            req.append("Start")
        if not _filled(e.get("experiment_alias")):
            rec.append("Title")
        if not richtext.to_text(e.get("experiment_description", "")).strip():
            rec.append("description")
        users = [u for u in m.get("users") or [] if _filled(u.get("name"))]
        if not users:
            rec.append("user name")
        elif not any(_filled(u.get("orcid")) for u in users):
            rec.append("ORCID of a user")
        for n, s in enumerate(m["samples"], 1):
            if not s.get("link") and not _filled(s.get("name")):
                rec.append(f"sample {n}: name")
        for n, ins in enumerate(m["instruments"], 1):
            lab = f"instrument {n}"
            if ins.get("technique") == CUSTOM:
                if not _filled(ins.get("method")):
                    rec.append(f"{lab}: technique")
                continue
            p = card_profile(ins)
            if p is None:
                continue
            r1, r2 = p.check(card_meta(m, n - 1))
            skip = {"Start", "End", "Title", "Experiment ID", "description", "user name", "ORCID of a user",
                    "Sample name", "Sample ID", "Elements", "Preparation date", "Physical form", "Project"}
            req += [f"{lab}: {x}" for x in r1 if x not in skip]
            rec += [f"{lab}: {x}" for x in r2 if x not in skip and not x.startswith(("chemical formula",))]
        return req, rec

    soft = {}      # {(section, key): value}: defaults of the form (e.g. the launch time); data of files, templates
    #                and imports replace them as if the field were empty

    def without_soft(self, meta):
        """``meta`` with the default values still unchanged removed (empty)."""
        m = copy.deepcopy(meta)
        for (sec, key), v in self.soft.items():
            cur = (m.get(sec) or {}).get(key)
            if _filled(cur) and (str(cur).strip() == v or emd.to_iso(cur) == emd.to_iso(v)):
                m[sec][key] = ""
        return m

    def merge(self, meta, other, overwrite=False):
        a, b = normalize(self.without_soft(meta) if self.soft else meta), normalize(other)
        if self.soft:                    # defaults only stay where the other data have nothing
            for (sec, key), v in self.soft.items():
                if (meta.get(sec) or {}).get(key) and not _filled((a.get(sec) or {}).get(key)) and \
                        not _filled((b.get(sec) or {}).get(key)):
                    a.setdefault(sec, {})[key] = meta[sec][key]
        out = emd.merge({k: a.get(k) for k in ("entry", "project", "users", "tags", "source")},
                        {k: b.get(k) for k in ("entry", "project", "users", "tags", "source")}, overwrite=overwrite)
        for k in ("entry", "project", "users", "tags", "source"):
            a[k] = out.get(k, a.get(k))
        links = list(a.get("links") or [])
        for x in b.get("links") or []:
            if x not in links:
                links.append(x)
        a["links"] = links
        if b.get("steps") and (overwrite or not a.get("steps")):
            a["steps"] = copy.deepcopy(b["steps"])

        def put(dst, src):
            for k, v in src.items():
                if k in ("fields",):
                    for kk, vv in v.items():
                        if _filled(vv) and (overwrite or not _filled(dst["fields"].get(kk))):
                            dst["fields"][kk] = vv
                elif k in ("custom", "parents", "files"):
                    if v and (overwrite or not dst.get(k)):
                        dst[k] = copy.deepcopy(v)
                elif k == "is_simulation":
                    if overwrite or not dst.get(k):
                        dst[k] = bool(v)
                elif _filled(v) and (overwrite or not _filled(dst.get(k))):
                    dst[k] = copy.deepcopy(v)
        for i, s in enumerate(b["samples"]):
            if i < len(a["samples"]):
                put(a["samples"][i], s)
            else:
                a["samples"].append(copy.deepcopy(s))
        used = set()
        for ins in b["instruments"]:
            j = next((j for j, x in enumerate(a["instruments"]) if j not in used and
                      x.get("technique") == ins.get("technique") and
                      (x.get("nxdl") == ins.get("nxdl") or not ins.get("nxdl") or not x.get("nxdl"))), None)
            if j is None and len(a["instruments"]) == 1 and len(b["instruments"]) == 1 and \
                    a["instruments"][0].get("technique") == "generic" and not a["instruments"][0].get("files"):
                a["instruments"][0] = copy.deepcopy(ins)          # an empty default instrument: replaced
                used.add(0)
                continue
            if j is None:
                a["instruments"].append(copy.deepcopy(ins))
                used.add(len(a["instruments"]) - 1)
            else:
                used.add(j)
                put(a["instruments"][j], ins)
        return mirrors(a)

    def combine(self, records):
        merged, conflicts = emd.combine([mirrors(legacy_to_lists(r)) for r in records])
        return merged, conflicts

    def from_file_hints(self, infos):
        m = emd.from_file_hints(infos)
        m["instrument"] = {k: v for k, v in (m.get("instrument") or {}).items() if k in ("vendor", "model")}
        return m

    def from_eln_data(self, d):
        d = d or {}
        da = d.get("data_assistant") or {}
        form = da.get("form")
        if isinstance(form, dict):
            return normalize(form)
        from . import profile as dprof
        tech = da.get("technique") or ("em" if "entry" in d and "instrument" in d else "")
        if tech in tq.TECHNIQUES and tech != "em":
            r = dprof.profile(tech, da.get("nxdl") or "").from_eln_data(d)
            r.setdefault("source", {})["technique"] = tech
            return normalize(r)
        r = emd.from_eln_data(d)
        r.setdefault("source", {})["technique"] = "em"
        return normalize(r)

    def from_nxem(self, path):
        from . import profile as dprof
        r = dprof.from_nexus(path)
        dfn = (r.get("source") or {}).get("definition") or ("NXem" if "voltage_kV" in (r.get("instrument") or {})
                                                            else "")
        from .app import DEF_TO_TECH
        tech = DEF_TO_TECH.get(dfn, "generic")
        r.setdefault("source", {}).update(technique=tech, definition=dfn)
        return normalize(r)

    def atom_types_of(self, meta):
        return emd.atom_types_of(mirrors(normalize(meta)))

    def eln_data(self, meta):
        m = normalize(meta)
        if not m["instruments"]:
            from . import profile as dprof
            return dprof.profile("generic").eln_data(m)
        p = card_profile(m["instruments"][0]) or card_profile({"technique": "generic"})
        return p.eln_data(card_meta(m, 0))

    def write_eln_data(self, meta, path):
        import yaml
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(self.eln_data(meta), f, sort_keys=False, allow_unicode=True)
        return path
