# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""NOMAD ELN entries of a data set of any technique (schema :mod:`data_assistant_nomad.schema_packages.assistant`,
or NOMAD's core ELN sections).

Files written for a data set ``<name>`` into its folder:

* ``<name>.archive.yaml``            the measurement (``DataAssistantMeasurement``): title, time, description,
  technique, definition, status, users, data files, NeXus files, the sample(s) and instrument(s) as references,
  and ``references`` to any other NOMAD entries (earlier measurements, analyses, protocols ...);
* ``<name>.eln_data.yaml``           the metadata for the technique's reader (:meth:`data_assistant.profile.Profile.eln_data`);
* ``<name>.sample.archive.yaml`` / ``<name>.instrument.archive.yaml``  the sample and the instrument as entries of
  their own -- unless the data set links existing NOMAD entries of the sample / instrument;
* after a conversion: ``<name>.nexus.archive.yaml`` (which file gave which NeXus file) and
  ``<name>.workflow.archive.yaml`` (the workflow graph).

A data set can be written without data files (an ELN entry only) and get data files later: :func:`write_eln` with
``previous`` (the archive of the entry) keeps its files and results.
"""
from __future__ import annotations

import html
import os

import yaml

from emingest import eln as emeln
from emingest import metadata as emd
from emingest import richtext

from . import techniques as tq

PKG = "data_assistant_nomad.schema_packages.assistant"
MEASUREMENT = f"{PKG}.DataAssistantMeasurement"
SAMPLE = f"{PKG}.DataAssistantSample"
INSTRUMENT = f"{PKG}.DataAssistantInstrument"
CONVERSION = f"{PKG}.DataAssistantConversion"
RESULT = f"{PKG}.DataAssistantResult"
CORE_MEASUREMENT = "nomad.datamodel.metainfo.eln.ELNMeasurement"
CORE_SAMPLE = "nomad.datamodel.metainfo.eln.ELNSample"
CORE_INSTRUMENT = "nomad.datamodel.metainfo.eln.ELNInstrument"
UP = emeln.UP
STATUSES = ["planned", "in progress", "measured", "analysed", "done"]
LINK_ROLES = ["sample", "parent sample", "instrument", "measurement", "analysis", "protocol", "publication", "other"]
STEP = f"{PKG}.DataAssistantStep"

_dump = emeln._dump
_pre = emeln._pre
_ref_path = emeln._ref_path
preview_svg = emeln.preview_svg
workflow_svg = emeln.workflow_svg
instrument_lab_id = emeln.instrument_lab_id


def _links(meta, role=None):
    return [x for x in meta.get("links") or [] if isinstance(x, dict) and x.get("reference")
            and (role is None or x.get("role") == role)]


def sample_archive(meta, schema="plugin"):
    d = emeln.sample_archive(meta, schema="core")["data"]
    s = meta.get("sample") or {}
    if schema == "plugin":
        d["m_def"] = SAMPLE
        for k in ("chemical_formula", "physical_form"):
            d[k] = str(s[k]) if s.get(k) not in (None, "") else None
        d["is_simulation"] = bool(s.get("is_simulation"))
        d["description"] = richtext.sanitize(s.get("history") or "") or None
        parents = [{"name": x.get("name") or "parent sample", "reference": x["reference"]}
                   for x in _links(meta, "parent sample")]
        d["parent_samples"] = parents or None
    return {"data": {k: v for k, v in d.items() if v is not None}}


def instrument_settings(meta, profile):
    """The technique fields of the instrument (group 'instrument' of the ELN template) as settings of the
    instrument entry: [dict(name=<field key>, value, unit)]."""
    out = []
    tv = meta.get("technique") or {}
    for f in getattr(profile, "tfields", []):
        if str(f["path"][0]).lower() != "instrument":
            continue
        v = tv.get(f["key"])
        if v not in (None, "", []):
            out.append({"name": f["key"], "value": str(v), "unit": f.get("unit") or None})
    return out


def instrument_archive(meta, technique, schema="plugin", settings=()):
    ins = meta.get("instrument") or {}
    name = ins.get("name") or " ".join(x for x in (ins.get("vendor"), ins.get("model")) if x) or technique.label
    d = {"m_def": INSTRUMENT if schema == "plugin" else CORE_INSTRUMENT, "name": str(name),
         "lab_id": instrument_lab_id(ins) or None}
    props = [("location", "Location"), ("vendor", "Vendor"), ("model", "Model"), ("serial_number", "Serial number")]
    if schema == "plugin":
        for k, _l in props:
            d[k] = str(ins[k]) if ins.get(k) not in (None, "") else None
        d["technique"] = technique.id
        d["settings"] = [{k: v for k, v in x.items() if v is not None} for x in settings] or None
    else:
        rows = [(lbl, ins.get(k)) for k, lbl in props] + [("Technique", technique.label)]
        t = "".join(f"<tr><td>{html.escape(a)}</td><td>{html.escape(str(b))}</td></tr>" for a, b in rows if b)
        d["description"] = f"<table>{t}</table>" if t else None
    return {"data": {k: v for k, v in d.items() if v is not None}}


def _technique_rows(meta, profile):
    """(label, value) of the filled technique fields (for the description of the core schema)."""
    out = []
    if not hasattr(profile, "tfields"):
        return out
    tv = meta.get("technique") or {}
    for f in profile.tfields:
        v = tv.get(f["key"])
        if v not in (None, "", []):
            out.append((f["key"].replace("::", " / "), f"{v} {f.get('unit') or ''}".strip()))
    return out


def steps_of(meta):
    """The protocol of the data set: [dict(name, start_time, end_time, comment, attachments)]."""
    out = []
    for st in meta.get("steps") or []:
        if not isinstance(st, dict) or not (st.get("name") or st.get("comment")):
            continue
        out.append({"name": str(st.get("name") or "step"), "start_time": emd.to_iso(st.get("start_time")) or None,
                    "end_time": emd.to_iso(st.get("end_time")) or None,
                    "comment": richtext.sanitize(st["comment"]) if st.get("comment") else None,
                    "attachments": [str(a) for a in st.get("attachments") or []] or None})
    return out


def eln_archive(name, meta, files, profile, schema="plugin", eln_data_file="", sample_refs=(), instrument_refs=(),
                results=(), previous=None):
    t = profile.tech if hasattr(profile, "tech") else tq.get("em")
    nxdl = getattr(profile, "nxdl", "NXem")
    e, p, ins = (meta.get(k) or {} for k in ("entry", "project", "instrument"))
    start = emd.to_iso(e.get("start_time")) or emd.now_iso()
    prev = ((previous or {}).get("data") or {}) if previous else {}
    data = {"m_def": MEASUREMENT if schema == "plugin" else CORE_MEASUREMENT,
            "name": str(e.get("experiment_alias") or name), "datetime": start,
            "description": emeln.description_html(meta) or None, "method": t.label,
            "samples": list(sample_refs) or None, "instruments": list(instrument_refs) or None,
            "location": ins.get("location") or None}
    if e.get("identifier_experiment"):
        data["lab_id"] = str(e["identifier_experiment"])
    ok = [r for r in results or () if r.get("status") == "ok"]
    links = [x for x in _links(meta) if x.get("role") not in ("sample", "instrument", "parent sample")]
    old_files = [x for x in prev.get("data_files") or [] if isinstance(x, dict)]
    old_res = [x for x in prev.get("results") or [] if isinstance(x, dict)]
    if schema == "plugin":
        data.update(technique=t.id, definition=nxdl, status=(meta.get("source") or {}).get("status") or
                    ("measured" if files or old_files else "planned"),
                    end_time=emd.to_iso(e.get("end_time")) or None, project_name=p.get("name") or None,
                    tags=list(meta.get("tags") or []) or None)
        users = []
        for u in meta.get("users") or []:
            d = {k: u.get(k) for k, _l, _v in emd.USER_FIELDS if k != "name"}
            first, last = emd.split_name(u.get("name"))
            d.update(first_name=first or None, last_name=last or None)
            if d.get("orcid"):
                d["orcid"] = emd.norm_orcid(d["orcid"]) or d["orcid"]
            if u.get("nomad_user_id"):
                d["user"] = str(u["nomad_user_id"])
            if any(v for v in d.values()):
                users.append({k: v for k, v in d.items() if v not in (None, "")})
        data["users"] = users or None
        new = [{"name": os.path.basename(f["path"]), "file": f["path"] if f.get("uploaded", True) else None,
                "kind": f.get("kind"), "format": f.get("format"), "shape": f.get("shape") or None,
                "size_mb": round(float(f.get("size") or 0) / 1e6, 3), "note": f.get("note")} for f in files]
        have = {x.get("file") or x.get("name") for x in new}
        data["data_files"] = [x for x in old_files if (x.get("file") or x.get("name")) not in have] + new or None
        data["eln_data_file"] = eln_data_file
        res = [{"m_def": RESULT, "name": os.path.basename(r["output"]), "nexus_file": r["output"],
                "source_file": r["inputs"][0], "reader": r.get("reader"), "definition": r.get("nxdl") or nxdl}
               for r in ok]
        outs = {x["nexus_file"] for x in res}
        res = [x for x in old_res if x.get("nexus_file") not in outs] + res
        data["results"] = res or None
        data["nexus_files"] = [x["nexus_file"] for x in res if x.get("nexus_file")] or None
        data["references"] = [{k: v for k, v in {
            "name": x.get("name") or x.get("reference"), "role": x.get("role") or "other", "note": x.get("note"),
            ("reference" if str(x["reference"]).startswith("../") else "url"): x["reference"]}.items() if v}
            for x in links] or None
        src = meta.get("source") or {}
        if src.get("elabftw_url"):
            data["elabftw_entry"] = src.get("elabftw_url")
        rows = _technique_rows(meta, profile)
        if rows:
            data["technique_parameters"] = [{"name": a, "value": b} for a, b in rows]
        data["steps"] = [dict({k: v for k, v in st.items() if v not in (None, "", [])}, m_def=STEP)
                         for st in steps_of(meta)] or None
    else:
        extra = []
        lis = "".join(f"<li>{html.escape(os.path.basename(f['path']))} ({html.escape(str(f.get('format') or ''))})"
                      "</li>" for f in files)
        if lis:
            extra.append(f"<h3>Data files</h3><ul>{lis}</ul>")
        rows = _technique_rows(meta, profile)
        if rows:
            extra.append("<h3>" + html.escape(t.label) + "</h3><table>" + "".join(
                f"<tr><td>{html.escape(a)}</td><td>{html.escape(b)}</td></tr>" for a, b in rows) + "</table>")
        if links:
            extra.append("<h3>Related entries</h3><ul>" + "".join(
                f"<li>{html.escape(x.get('role') or '')}: {html.escape(x.get('name') or x['reference'])}</li>"
                for x in links) + "</ul>")
        data["description"] = (data["description"] or "") + "".join(extra)
        data["tags"] = list(meta.get("tags") or []) + [t.id]
        if ok:
            data["results"] = [{"name": os.path.basename(r["output"])} for r in ok]
    return {"data": {k: v for k, v in data.items() if v is not None}}


def write_eln(folder, name, meta, files, profile, prefix="", schema="plugin", results=(), previous=None):
    """Write the ELN files of the data set into ``folder`` (see the module).  Returns {kind: local path}."""
    os.makedirs(folder, exist_ok=True)
    pre = _pre(prefix)
    t = profile.tech if hasattr(profile, "tech") else tq.get("em")
    eln_yaml = f"{name}.eln_data.yaml"
    out = {"eln_data": profile.write_eln_data(meta, os.path.join(folder, eln_yaml))}
    s_links, i_links = _links(meta, "sample"), _links(meta, "instrument")
    src = meta.get("source") or {}
    s_refs = [{"name": x.get("name") or "sample", "reference": x["reference"]} for x in s_links]
    i_refs = [{"name": x.get("name") or "instrument", "reference": x["reference"]} for x in i_links]
    if src.get("sample_ref") and not s_refs:
        s_refs = [{"name": (meta.get("sample") or {}).get("name") or "sample", "reference": src["sample_ref"]}]
    if src.get("instrument_ref") and not i_refs:
        i_refs = [{"name": (meta.get("instrument") or {}).get("name") or "instrument",
                   "reference": src["instrument_ref"]}]
    s = meta.get("sample") or {}
    if not s_refs and (s.get("name") or s.get("chemical_formula")):
        out["sample"] = _dump(os.path.join(folder, f"{name}.sample.archive.yaml"), sample_archive(meta, schema))
        s_refs = [{"name": s.get("name") or "sample", "reference": f"{UP}{pre}{name}.sample.archive.yaml#/data"}]
        if s.get("identifier_sample"):
            s_refs[0]["lab_id"] = str(s["identifier_sample"])
    ins = meta.get("instrument") or {}
    if not i_refs and any(ins.get(k) for k in ("name", "vendor", "model")):
        out["instrument"] = _dump(os.path.join(folder, f"{name}.instrument.archive.yaml"),
                                  instrument_archive(meta, t, schema, instrument_settings(meta, profile)))
        i_refs = [{"name": ins.get("name") or " ".join(x for x in (ins.get("vendor"), ins.get("model")) if x),
                   "reference": f"{UP}{pre}{name}.instrument.archive.yaml#/data"}]
    out["eln"] = _dump(os.path.join(folder, f"{name}.archive.yaml"),
                       eln_archive(name, meta, files, profile, schema=schema, eln_data_file=pre + eln_yaml,
                                   sample_refs=s_refs, instrument_refs=i_refs, results=results, previous=previous))
    out["provenance"] = _dump(os.path.join(folder, f"{name}.provenance.archive.yaml"),
                              provenance(name, meta, f"{pre}{name}.archive.yaml", s_refs, i_refs, results, previous))
    return out


def provenance(name, meta, eln_path, sample_refs, instrument_refs, results=(), previous=None):
    """Workflow of the data set (NOMAD workflow2): parent samples -> sample(s) -> measurement (with the instrument)
    -> NeXus files and the analyses linked to it."""
    meas = f"{UP}{eln_path}#/data"
    title = (meta.get("entry") or {}).get("experiment_alias") or name
    parents = [{"name": f"parent: {x.get('name') or 'sample'}", "section": x["reference"]}
               for x in _links(meta, "parent sample")]
    samples = [{"name": f"sample: {x.get('name')}", "section": x["reference"]} for x in sample_refs]
    instr = [{"name": f"instrument: {x.get('name')}", "section": x["reference"]} for x in instrument_refs]
    tasks = []
    if parents and samples:
        tasks.append({"m_def": "nomad.datamodel.metainfo.workflow.Task", "name": "sample preparation",
                      "inputs": [dict(x) for x in parents], "outputs": [dict(x) for x in samples]})
    prev = ((previous or {}).get("data") or {}) if previous else {}
    ok = [r for r in results or () if r.get("status") == "ok"]
    nx = [{"name": os.path.basename(r["output"]), "section": f"{UP}{r['output']}#/data"} for r in ok]
    have = {x["section"] for x in nx}
    nx += [{"name": os.path.basename(x["nexus_file"]), "section": f"{UP}{x['nexus_file']}#/data"}
           for x in prev.get("results") or [] if isinstance(x, dict) and x.get("nexus_file")
           and f"{UP}{x['nexus_file']}#/data" not in have]
    tasks.append({"m_def": "nomad.datamodel.metainfo.workflow.Task", "name": f"measurement: {title}",
                  "inputs": [dict(x) for x in samples + instr] or [{"name": "ELN entry", "section": meas}],
                  "outputs": [{"name": "ELN entry", "section": meas}] + [dict(x) for x in nx]})
    analyses = [{"name": f"{x.get('role')}: {x.get('name') or 'entry'}", "section": x["reference"]}
                for x in _links(meta) if x.get("role") == "analysis"]
    for a in analyses:
        tasks.append({"m_def": "nomad.datamodel.metainfo.workflow.Task", "name": a["name"],
                      "inputs": [{"name": "ELN entry", "section": meas}] + [dict(x) for x in nx],
                      "outputs": [dict(a)]})
    earlier = [{"name": f"earlier: {x.get('name') or 'measurement'}", "section": x["reference"]}
               for x in _links(meta) if x.get("role") in ("measurement", "protocol")]
    inputs = parents + samples + instr + earlier
    outputs = [{"name": "ELN entry", "section": meas}] + nx + analyses
    return {"workflow2": {"name": f"{title}: sample → measurement → analysis",
                          "inputs": inputs or [{"name": "ELN entry", "section": meas}], "outputs": outputs,
                          "tasks": tasks}}


def add_results(eln_path, out_path, results):
    """Copy of the ELN archive with the NeXus files of ``results`` (the conversion action)."""
    try:
        with open(eln_path, encoding="utf-8") as f:
            arch = yaml.safe_load(f) or {}
    except OSError:
        return ""
    d = arch.get("data") or {}
    ok = [r for r in results if r.get("status") == "ok"]
    if not ok or not d:
        return ""
    if d.get("m_def") == MEASUREMENT:
        res = [x for x in d.get("results") or [] if isinstance(x, dict)]
        outs = {r["output"] for r in ok}
        res = [x for x in res if x.get("nexus_file") not in outs] + [
            {"m_def": RESULT, "name": os.path.basename(r["output"]), "nexus_file": r["output"],
             "source_file": r["inputs"][0], "reader": r.get("reader"), "definition": r.get("nxdl")} for r in ok]
        d["results"] = res
        d["nexus_files"] = [x["nexus_file"] for x in res if x.get("nexus_file")]
        if d.get("status") in (None, "planned", "in progress"):
            d["status"] = "measured"
    elif d.get("m_def") == emeln.PLUGIN_SECTION:
        return emeln.add_results(eln_path, out_path, results)
    else:
        d["results"] = [{"name": os.path.basename(r["output"])} for r in ok]
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    return _dump(out_path, arch)


def write_conversion(folder, name, results, data_files, prefix="", eln_entry="", schema="plugin", software=""):
    """``<name>.nexus.archive.yaml`` (conversion record) and ``<name>.workflow.archive.yaml``."""
    from . import __version__
    os.makedirs(folder, exist_ok=True)
    pre = _pre(prefix)
    conv_name = f"{name}.nexus.archive.yaml"
    ok = [r for r in results if r.get("status") == "ok"]
    routes = sorted({r.get("reader") or "" for r in results} - {""})
    conv = {"m_def": CONVERSION if schema == "plugin" else "nomad.datamodel.metainfo.eln.ELNAnalysis",
            "name": f"{name}: NeXus conversion", "datetime": emd.now_iso(),
            "description": (f"<p>Conversion of {len(results)} data file group(s) to NeXus with pynxtools "
                            f"(reader(s) {html.escape(', '.join(routes) or '-')}; Data Assistant {__version__}); "
                            f"{len(ok)} converted.</p>")}
    if schema == "plugin":
        if eln_entry:
            conv["eln_entry"] = f"{UP}{eln_entry}#/data"
        conv["software"] = software or f"Data Assistant {__version__}"
        conv["conversions"] = [{"name": os.path.basename(r["inputs"][0]), "input_files": list(r["inputs"]),
                                "nexus_file": r["output"] if r.get("status") == "ok" else None,
                                "status": r.get("status"), "message": r.get("message"),
                                "validation_warnings": int(r.get("warnings") or 0),
                                "runtime": float(r.get("runtime_s") or 0), "reader": r.get("reader"),
                                "route": r.get("route"), "definition": r.get("nxdl"),
                                "fallback_reason": r.get("fallback_reason") or None} for r in results]
    else:
        lis = "".join(f"<li>{html.escape(', '.join(r['inputs']))} &rarr; {html.escape(r['output'])}: "
                      f"{html.escape(r.get('status', ''))} {html.escape(r.get('message', ''))}</li>" for r in results)
        conv["description"] += f"<ul>{lis}</ul>"
    paths = {"conversion": _dump(os.path.join(folder, conv_name), {"data": conv})}
    idx = {p: i for i, p in enumerate(data_files)}

    def file_ref(p):
        if eln_entry and p in idx and schema == "plugin":
            return f"{UP}{eln_entry}#/data/data_files/{idx[p]}"
        return f"{UP}{eln_entry}#/data" if eln_entry else f"{UP}{pre}{conv_name}#/data"

    meta_ref = {"name": "metadata (ELN)", "section": f"{UP}{eln_entry}#/data"} if eln_entry else None
    inputs, tasks, outputs = [], [], []
    for k, r in enumerate(results):
        ins = [{"name": os.path.basename(p), "section": file_ref(p)} for p in r["inputs"]]
        inputs += ins
        t = {"m_def": "nomad.datamodel.metainfo.workflow.Task", "name": f"NeXus: {os.path.basename(r['inputs'][0])}",
             "inputs": [dict(x) for x in ins] + ([dict(meta_ref)] if meta_ref else [])}
        if r.get("status") == "ok":
            o = {"name": os.path.basename(r["output"]), "section": f"{UP}{r['output']}#/data"}
            outputs.append(o)
            t["outputs"] = [dict(o)]
        else:
            t["outputs"] = [{"name": f"{r.get('status')}: {os.path.basename(r['inputs'][0])}",
                             "section": f"{UP}{pre}{conv_name}#/data"}]
        tasks.append(t)
    if meta_ref:
        inputs.insert(0, meta_ref)
    seen, uniq = set(), []
    for x in inputs:
        if x["section"] not in seen:
            seen.add(x["section"])
            uniq.append(x)
    outputs.append({"name": "conversion record", "section": f"{UP}{pre}{conv_name}#/data"})
    wf = {"workflow2": {"name": f"{name}: data -> NeXus", "inputs": uniq, "outputs": outputs, "tasks": tasks}}
    paths["workflow"] = _dump(os.path.join(folder, f"{name}.workflow.archive.yaml"), wf)
    return paths


def meta_from_archive(arch, resolve=None, profile=None):
    """Metadata of an ELN entry of the Data Assistant (or of EMingest) -- to reuse it or to add data to it."""
    d = (arch or {}).get("data") or {}
    if d.get("m_def") == emeln.PLUGIN_SECTION:
        return emeln.meta_from_archive(arch, resolve=resolve)
    m = emeln.meta_from_archive({"data": dict(d, m_def=emeln.PLUGIN_SECTION)}, resolve=resolve)
    m.update(technique={}, nexus={}, links=[])
    m["sample"].pop("thickness_unit", None)
    for x in d.get("references") or []:
        if isinstance(x, dict) and (x.get("reference") or x.get("url")):
            y = {k: x.get(k) for k in ("name", "role", "note") if x.get(k)}
            y["reference"] = x.get("reference") or x.get("url")
            m["links"].append(y)
    for key, role in (("samples", "sample"), ("instruments", "instrument")):
        for x in d.get(key) or []:
            ref = (x or {}).get("reference") if isinstance(x, dict) else None
            if ref and not str(ref).startswith(UP):          # an entry of another data set: keep the link
                m["links"].append({"name": x.get("name") or role, "reference": ref, "role": role})
    m["steps"] = [{k: x.get(k) for k in ("name", "start_time", "end_time", "comment", "attachments") if x.get(k)}
                  for x in d.get("steps") or [] if isinstance(x, dict)]
    m.setdefault("source", {})
    if d.get("status"):
        m["source"]["status"] = d["status"]
    if d.get("technique"):
        m["source"]["technique"] = d["technique"]
    if d.get("definition"):
        m["source"]["definition"] = d["definition"]
    return m


class ElnModule:
    """The functions of :mod:`emingest.eln` that the app calls, for one technique (profile)."""

    PLUGIN_SECTION = MEASUREMENT
    UP = UP

    def __init__(self, profile):
        self.profile = profile

    def write_eln(self, folder, name, meta, files, prefix="", schema="plugin", results=(), previous=None):
        return write_eln(folder, name, meta, files, self.profile, prefix=prefix, schema=schema, results=results,
                         previous=previous)

    def meta_from_archive(self, arch, resolve=None):
        m = meta_from_archive(arch, resolve=resolve, profile=self.profile)
        if hasattr(self.profile, "empty"):
            base = self.profile.empty()
            base.update({k: v for k, v in m.items() if v not in (None, {})} if isinstance(m, dict) else {})
            return base
        return m

    add_results = staticmethod(add_results)
    write_conversion = staticmethod(write_conversion)
    preview_svg = staticmethod(preview_svg)
    workflow_svg = staticmethod(workflow_svg)
    instrument_lab_id = staticmethod(instrument_lab_id)
    _ref_path = staticmethod(_ref_path)
