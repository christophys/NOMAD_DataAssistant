# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""NOMAD ELN entries of a data set with any number of samples and instruments (schema
:mod:`data_assistant_nomad.schema_packages.assistant`, built on NOMAD's base sections; or NOMAD's core ELN
sections).  The metadata are those of :mod:`data_assistant.model`.

Files written for a data set ``<name>`` into its folder:

* ``<name>.archive.yaml``  the measurement (``DataAssistantMeasurement``): title, time, description, status, users,
  the samples and instruments as references, one ``methods`` section per instrument (technique, NeXus definition,
  ontology term (CHAMEO), its data files, eln_data file, NeXus files and parameters), data files, NeXus files,
  steps of the protocol and ``references`` to other NOMAD entries;
* ``<name>.eln_data.yaml`` (first converted instrument) / ``<name>.<technique>_<n>.eln_data.yaml``  the metadata
  for the reader of each converted instrument (:meth:`data_assistant.profile.Profile.eln_data`);
* ``<name>.sample.archive.yaml`` (``_2`` ...) / ``<name>.instrument.archive.yaml`` (``_2`` ...)  the samples and
  instruments as entries of their own -- unless an existing NOMAD entry is linked instead;
* ``<name>.data_assistant.yaml``  the whole form (to load it again, e.g. to add data later);
* ``<name>.provenance.archive.yaml``  the workflow parent samples -> samples -> measurements (one per instrument)
  -> NeXus files -> analyses;
* after a conversion: ``<name>.nexus.archive.yaml`` and ``<name>.workflow.archive.yaml`` (as EMingest).

A data set can be written without data files (an ELN entry only) and get data files later: ``previous`` (the
archive of the entry) keeps its files and results.
"""
from __future__ import annotations

import html
import os

import yaml

from emingest import eln as emeln
from emingest import metadata as emd
from emingest import richtext

from . import model
from . import techniques as tq

PKG = "data_assistant_nomad.schema_packages.assistant"
MEASUREMENT = f"{PKG}.DataAssistantMeasurement"
SAMPLE = f"{PKG}.DataAssistantSample"
INSTRUMENT = f"{PKG}.DataAssistantInstrument"
CONVERSION = f"{PKG}.DataAssistantConversion"
RESULT = f"{PKG}.DataAssistantResult"
METHOD = f"{PKG}.DataAssistantMethod"
STEP = f"{PKG}.DataAssistantStep"
CORE_MEASUREMENT = "nomad.datamodel.metainfo.eln.ELNMeasurement"
CORE_SAMPLE = "nomad.datamodel.metainfo.eln.ELNSample"
CORE_INSTRUMENT = "nomad.datamodel.metainfo.eln.ELNInstrument"
UP = emeln.UP
STATUSES = ["planned", "in progress", "measured", "analysed", "done"]
LINK_ROLES = ["measurement", "analysis", "protocol", "publication", "sample", "parent sample", "instrument", "other"]

_dump = emeln._dump
_pre = emeln._pre
_ref_path = emeln._ref_path
preview_svg = emeln.preview_svg
workflow_svg = emeln.workflow_svg
instrument_lab_id = emeln.instrument_lab_id


def _links(meta, role=None):
    return [x for x in meta.get("links") or [] if isinstance(x, dict) and x.get("reference")
            and (role is None or x.get("role") == role)]


def _clean(d):
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _params(fields, custom, profile=None):
    """Filled fields of the technique and custom fields -> [dict(name, value, unit, iri)]."""
    out = []
    units = {f["key"]: f.get("unit") for f in getattr(profile, "tfields", [])} if profile is not None else {}
    for k, v in (fields or {}).items():
        if v not in (None, "", [], False):
            out.append(_clean({"name": k.replace("::", " / "), "value": str(v), "unit": units.get(k)}))
    for c in custom or []:
        if c.get("name") or c.get("value"):
            out.append(_clean({"name": c.get("name"), "value": str(c.get("value", "")), "unit": c.get("unit"),
                               "iri": c.get("iri")}))
    return out


def sample_archive(s, meta, schema="plugin"):
    """A sample of ``meta['samples']`` as an entry (``CompositeSystem``)."""
    one = dict(meta, sample={k: s.get(k) for k in model.SAMPLE_KEYS})
    d = emeln.sample_archive(one, schema="core")["data"]
    if schema == "plugin":
        d["m_def"] = SAMPLE
        for k in ("chemical_formula", "physical_form", "sample_type", "sample_type_iri", "material_state",
                  "material_state_iri"):
            d[k] = str(s[k]) if s.get(k) not in (None, "") else None
        d["is_simulation"] = bool(s.get("is_simulation"))
        d["description"] = richtext.sanitize(s.get("history") or "") or None
        d["parent_samples"] = [{"name": x.get("name") or "parent sample", "reference": x["reference"]}
                               for x in s.get("parents") or [] if x.get("reference")] or None
        d["properties"] = _params({}, s.get("custom")) or None
    return {"data": _clean(d)}


def instrument_archive(ins, schema="plugin"):
    """An instrument of ``meta['instruments']`` as an entry (``Instrument``) with its settings."""
    t = tq.TECHNIQUES.get(ins.get("technique"))
    name = ins.get("name") or " ".join(x for x in (ins.get("vendor"), ins.get("model")) if x) or \
        ins.get("instrument_type") or (t.label if t else ins.get("method")) or "instrument"
    d = {"m_def": INSTRUMENT if schema == "plugin" else CORE_INSTRUMENT, "name": str(name),
         "lab_id": instrument_lab_id(ins) or None}
    props = [("location", "Location"), ("vendor", "Vendor"), ("model", "Model"), ("serial_number", "Serial number"),
             ("instrument_type", "Kind")]
    settings = []
    prof = model.card_profile(ins) if ins.get("technique") != "em" else None
    inst_keys = {f["key"] for f in getattr(prof, "tfields", []) if str(f["path"][0]).lower() == "instrument"}
    for k, v in (ins.get("fields") or {}).items():
        if v not in (None, "", [], False) and (k in inst_keys or ins.get("technique") == "em"):
            settings.append({"name": k, "value": str(v)})
    for c in ins.get("custom") or []:
        if c.get("name"):
            settings.append(_clean({"name": c["name"], "value": str(c.get("value", "")), "unit": c.get("unit"),
                                    "iri": c.get("iri")}))
    if schema == "plugin":
        for k, _l in props:
            d[k] = str(ins[k]) if ins.get(k) not in (None, "") else None
        d.update(technique=ins.get("technique"), definition=ins.get("nxdl") or None, method=ins.get("method") or None,
                 method_iri=ins.get("method_iri") or None, instrument_type_iri=ins.get("instrument_type_iri") or None,
                 settings=settings or None)
    else:
        rows = [(lbl, ins.get(k)) for k, lbl in props] + [("Technique", ins.get("method") or (t.label if t else ""))]
        rows += [(x["name"], f"{x['value']} {x.get('unit') or ''}".strip()) for x in settings]
        tb = "".join(f"<tr><td>{html.escape(str(a))}</td><td>{html.escape(str(b))}</td></tr>" for a, b in rows if b)
        d["description"] = f"<table>{tb}</table>" if tb else None
    return {"data": _clean(d)}


def steps_of(meta):
    """The protocol of the data set: [dict(name, start_time, end_time, comment, attachments, iri)]."""
    out = []
    for st in meta.get("steps") or []:
        if not isinstance(st, dict) or not (st.get("name") or st.get("comment")):
            continue
        out.append({"name": str(st.get("name") or "step"), "start_time": emd.to_iso(st.get("start_time")) or None,
                    "end_time": emd.to_iso(st.get("end_time")) or None,
                    "comment": richtext.sanitize(st["comment"]) if st.get("comment") else None,
                    "attachments": [str(a) for a in st.get("attachments") or []] or None,
                    "iri": st.get("iri") or None})
    return out


def _suffix(i, n):
    return "" if i == 0 else f"_{i + 1}"


def eln_data_name(name, meta, i):
    """File name of the eln_data.yaml of instrument i (the first converted one: <name>.eln_data.yaml)."""
    conv = [j for j, x in enumerate(meta["instruments"]) if model.converts(x)]
    if conv and conv[0] == i:
        return f"{name}.eln_data.yaml"
    tech, _n = model.converter_args(meta["instruments"][i])
    return f"{name}.{tech}_{i + 1}.eln_data.yaml"


def write_dataset(folder, name, meta, files, prefix="", schema="plugin", results=(), previous=None):
    """Write the ELN files of the data set (see the module).  ``files``: [dict(path (in the upload), name (in tab 1),
    kind, format, shape, size, note, uploaded)].  Returns {kind: local path} with ``eln_data_<i>`` per converted
    instrument (and ``eln_data`` for the first)."""
    os.makedirs(folder, exist_ok=True)
    meta = model.normalize(meta)
    pre = _pre(prefix)
    out = {}
    by_name = {f.get("name") or os.path.basename(f["path"]): f for f in files}
    # samples
    s_refs = []
    for i, s in enumerate(meta["samples"]):
        if s.get("link") and s["link"].get("reference"):
            s_refs.append({"name": s.get("name") or s["link"].get("name") or "sample", "reference": s["link"]["reference"]})
        elif s.get("name") or s.get("chemical_formula") or s.get("identifier_sample"):
            fn = f"{name}.sample{_suffix(i, len(meta['samples']))}.archive.yaml"
            out[f"sample_{i}"] = _dump(os.path.join(folder, fn), sample_archive(s, meta, schema))
            r = {"name": s.get("name") or f"sample {i + 1}", "reference": f"{UP}{pre}{fn}#/data"}
            if s.get("identifier_sample"):
                r["lab_id"] = str(s["identifier_sample"])
            s_refs.append(r)
        else:
            s_refs.append(None)
    for x in _links(meta, "sample"):                  # links of Data Assistant 0.1
        s_refs.append({"name": x.get("name") or "sample", "reference": x["reference"]})
    # instruments and their eln_data
    i_refs, methods = [], []
    for i, ins in enumerate(meta["instruments"]):
        if ins.get("link") and ins["link"].get("reference"):
            ref = {"name": ins.get("name") or ins["link"].get("name") or "instrument",
                   "reference": ins["link"]["reference"]}
        elif any(ins.get(k) for k in ("name", "vendor", "model", "instrument_type")) or ins.get("custom") or \
                any(v not in (None, "", False) for v in (ins.get("fields") or {}).values()):
            fn = f"{name}.instrument{_suffix(i, 0)}.archive.yaml"
            out[f"instrument_{i}"] = _dump(os.path.join(folder, fn), instrument_archive(ins, schema))
            ref = {"name": model.card_label(ins), "reference": f"{UP}{pre}{fn}#/data"}
        else:
            ref = None
        i_refs.append(ref)
        eln_rel = ""
        prof = model.card_profile(ins) if ins.get("technique") != model.CUSTOM or ins.get("nxdl") else None
        if model.converts(ins) or ins.get("technique") == "em":
            fn = eln_data_name(name, meta, i)
            cm = model.card_meta(meta, i)
            if ins.get("technique") == "em":
                path = emd.write_eln_data(cm, os.path.join(folder, fn))
            else:
                path = prof.write_eln_data(cm, os.path.join(folder, fn))
            out[f"eln_data_{i}"] = path
            out.setdefault("eln_data", path)
            eln_rel = pre + fn
        mine = [r for r in results or () if r.get("card") == i and r.get("status") == "ok"]
        dfiles = [by_name[f]["path"] for f in ins.get("files") or [] if f in by_name and by_name[f].get("uploaded")]
        t = tq.TECHNIQUES.get(ins.get("technique"))
        s_i = int(ins.get("sample") or 0)
        methods.append(_clean({
            "m_def": METHOD, "name": model.card_label(ins, i + 1), "technique": ins.get("technique"),
            "definition": ins.get("nxdl") or None,
            "method": ins.get("method") or (t.label if t else None), "method_iri": ins.get("method_iri") or None,
            "instrument_type": ins.get("instrument_type") or None,
            "instrument_type_iri": ins.get("instrument_type_iri") or None,
            "instrument": ref["reference"] if ref else None,
            "sample": (s_refs[s_i] or {}).get("reference") if 0 <= s_i < len(s_refs) and s_refs[s_i] else None,
            "data_files": dfiles or None, "eln_data_file": eln_rel or None,
            "nexus_files": [r["output"] for r in mine] or None,
            "parameters": _params(ins.get("fields"), ins.get("custom"), prof) or None}))
    out["form"] = _dump(os.path.join(folder, f"{name}.data_assistant.yaml"),
                        {"data_assistant_form": _plain(meta)})
    out["eln"] = _dump(os.path.join(folder, f"{name}.archive.yaml"),
                       measurement_archive(name, meta, files, methods, [r for r in s_refs if r],
                                           [r for r in i_refs if r], schema, results, previous,
                                           form_file=f"{pre}{name}.data_assistant.yaml",
                                           eln_data_file=(out.get("eln_data") and pre + os.path.basename(out["eln_data"]))
                                           or ""))
    out["provenance"] = _dump(os.path.join(folder, f"{name}.provenance.archive.yaml"),
                              provenance(name, meta, f"{pre}{name}.archive.yaml", s_refs, i_refs, results, previous))
    return out


def _plain(o):
    from .profile import _plain as p
    return p(o)


def measurement_archive(name, meta, files, methods, sample_refs, instrument_refs, schema="plugin", results=(),
                        previous=None, form_file="", eln_data_file=""):
    e, p = meta.get("entry") or {}, meta.get("project") or {}
    ins0 = meta["instruments"][0] if meta["instruments"] else {}
    t0 = tq.TECHNIQUES.get(ins0.get("technique"))
    start = emd.to_iso(e.get("start_time")) or emd.now_iso()
    prev = ((previous or {}).get("data") or {}) if previous else {}
    method = ", ".join(dict.fromkeys(m.get("method") or m.get("technique") or "" for m in methods if m)) or None
    data = {"m_def": MEASUREMENT if schema == "plugin" else CORE_MEASUREMENT,
            "name": str(e.get("experiment_alias") or name), "datetime": start,
            "description": emeln.description_html(model.mirrors(dict(meta))) or None, "method": method,
            "samples": list(sample_refs) or None, "instruments": [dict(r) for r in instrument_refs] or None,
            "location": ins0.get("location") or None}
    if e.get("identifier_experiment"):
        data["lab_id"] = str(e["identifier_experiment"])
    ok = [r for r in results or () if r.get("status") == "ok"]
    links = [x for x in _links(meta) if x.get("role") not in ("sample", "instrument", "parent sample")]
    old_files = [x for x in prev.get("data_files") or [] if isinstance(x, dict)]
    old_res = [x for x in prev.get("results") or [] if isinstance(x, dict)]
    if schema == "plugin":
        data.update(technique=ins0.get("technique") or None, definition=ins0.get("nxdl") or None,
                    status=(meta.get("source") or {}).get("status") or ("measured" if files or old_files else "planned"),
                    end_time=emd.to_iso(e.get("end_time")) or None, project_name=p.get("name") or None,
                    tags=list(meta.get("tags") or []) or None, form_file=form_file or None,
                    eln_data_file=eln_data_file or None)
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
                users.append(_clean(d))
        data["users"] = users or None
        new = [_clean({"name": os.path.basename(f["path"]), "file": f["path"] if f.get("uploaded", True) else None,
                       "kind": f.get("kind"), "format": f.get("format"), "shape": f.get("shape") or None,
                       "size_mb": round(float(f.get("size") or 0) / 1e6, 3), "note": f.get("note")}) for f in files]
        have = {x.get("file") or x.get("name") for x in new}
        data["data_files"] = [x for x in old_files if (x.get("file") or x.get("name")) not in have] + new or None
        res = [{"m_def": RESULT, "name": os.path.basename(r["output"]), "nexus_file": r["output"],
                "source_file": r["inputs"][0], "reader": r.get("reader"), "definition": r.get("nxdl")} for r in ok]
        outs = {x["nexus_file"] for x in res}
        res = [x for x in old_res if x.get("nexus_file") not in outs] + res
        data["results"] = res or None
        data["nexus_files"] = [x["nexus_file"] for x in res if x.get("nexus_file")] or None
        old_m = {m.get("name"): m for m in prev.get("methods") or [] if isinstance(m, dict)}
        for m in methods:                          # keep the NeXus files of earlier data of the same instrument
            o = old_m.get(m.get("name"))
            if o and o.get("nexus_files"):
                m["nexus_files"] = list(dict.fromkeys((o.get("nexus_files") or []) + (m.get("nexus_files") or [])))
            if o and o.get("data_files"):
                m["data_files"] = list(dict.fromkeys((o.get("data_files") or []) + (m.get("data_files") or [])))
        data["methods"] = [m for m in methods if m] or None
        data["references"] = [_clean({
            "name": x.get("name") or x.get("reference"), "role": x.get("role") or "other", "note": x.get("note"),
            ("reference" if str(x["reference"]).startswith("../") else "url"): x["reference"]}) for x in links] or None
        src = meta.get("source") or {}
        if src.get("elabftw_url"):
            data["elabftw_entry"] = src.get("elabftw_url")
        data["steps"] = [dict(_clean(st), m_def=STEP) for st in steps_of(meta)] or None
    else:
        extra = []
        lis = "".join(f"<li>{html.escape(os.path.basename(f['path']))} ({html.escape(str(f.get('format') or ''))})"
                      "</li>" for f in files)
        if lis:
            extra.append(f"<h3>Data files</h3><ul>{lis}</ul>")
        for m in methods:
            rows = m.get("parameters") or []
            extra.append("<h3>" + html.escape(m.get("name") or "") + "</h3>" + ("<table>" + "".join(
                f"<tr><td>{html.escape(x['name'])}</td><td>{html.escape(x['value'])} {html.escape(x.get('unit') or '')}"
                f"</td></tr>" for x in rows) + "</table>" if rows else ""))
        if links:
            extra.append("<h3>Related entries</h3><ul>" + "".join(
                f"<li>{html.escape(x.get('role') or '')}: {html.escape(x.get('name') or x['reference'])}</li>"
                for x in links) + "</ul>")
        data["description"] = (data["description"] or "") + "".join(extra)
        data["tags"] = list(meta.get("tags") or []) + [m["technique"] for m in methods if m.get("technique")]
        if ok:
            data["results"] = [{"name": os.path.basename(r["output"])} for r in ok]
    return {"data": _clean(data)}


def write_eln(folder, name, meta, files, profile=None, prefix="", schema="plugin", results=(), previous=None):
    """:func:`write_dataset` for metadata of one technique (``profile``: its :class:`~data_assistant.profile.Profile`)."""
    m = model.normalize(dict(meta, source=dict(meta.get("source") or {}, **(
        {"technique": profile.tech.id, "definition": profile.nxdl} if hasattr(profile, "tech") else {}))))
    if profile is not None and hasattr(profile, "tech") and not m["instruments"]:
        m["instruments"] = [model.new_instrument(profile.tech.id, profile.nxdl)]
    if profile is not None and hasattr(profile, "tech") and m["instruments"]:
        m["instruments"][0]["files"] = [f.get("name") or os.path.basename(f["path"]) for f in files]
    return write_dataset(folder, name, m, files, prefix=prefix, schema=schema, results=results, previous=previous)


def provenance(name, meta, eln_path, sample_refs, instrument_refs, results=(), previous=None):
    """Workflow (NOMAD workflow2): parent samples -> samples -> one measurement per instrument (with its sample
    and instrument) -> NeXus files -> the analyses linked to the data set."""
    meas = f"{UP}{eln_path}#/data"
    title = (meta.get("entry") or {}).get("experiment_alias") or name
    tasks, inputs = [], []
    samples = [None if r is None else {"name": f"sample: {r.get('name')}", "section": r["reference"]}
               for r in sample_refs]
    for i, s in enumerate(meta["samples"]):
        parents = [{"name": f"parent: {x.get('name') or 'sample'}", "section": x["reference"]}
                   for x in s.get("parents") or [] if x.get("reference")]
        parents += [{"name": f"parent: {x.get('name') or 'sample'}", "section": x["reference"]}
                    for x in _links(meta, "parent sample") if i == 0]
        if parents and i < len(samples) and samples[i]:
            tasks.append({"m_def": "nomad.datamodel.metainfo.workflow.Task",
                          "name": f"preparation of {s.get('name') or f'sample {i + 1}'}",
                          "inputs": [dict(x) for x in parents], "outputs": [dict(samples[i])]})
            inputs += parents
    prev = ((previous or {}).get("data") or {}) if previous else {}
    ok = [r for r in results or () if r.get("status") == "ok"]
    all_nx = []
    for i, ins in enumerate(meta["instruments"] or [{}]):
        mine = [r for r in ok if r.get("card", 0) == i]
        nx = [{"name": os.path.basename(r["output"]), "section": f"{UP}{r['output']}#/data"} for r in mine]
        if i == 0:
            have = {x["section"] for x in nx}
            nx += [{"name": os.path.basename(x["nexus_file"]), "section": f"{UP}{x['nexus_file']}#/data"}
                   for x in prev.get("results") or [] if isinstance(x, dict) and x.get("nexus_file")
                   and f"{UP}{x['nexus_file']}#/data" not in have]
        all_nx += nx
        s_i = int(ins.get("sample") or 0) if ins else 0
        ins_in = [dict(samples[s_i])] if 0 <= s_i < len(samples) and samples[s_i] else \
            [dict(x) for x in samples if x][:1]
        if i < len(instrument_refs) and instrument_refs[i]:
            ins_in.append({"name": f"instrument: {instrument_refs[i].get('name')}",
                           "section": instrument_refs[i]["reference"]})
        tasks.append({"m_def": "nomad.datamodel.metainfo.workflow.Task",
                      "name": f"measurement: {model.card_label(ins) if ins else title}",
                      "inputs": ins_in or [{"name": "ELN entry", "section": meas}],
                      "outputs": [{"name": "ELN entry", "section": meas}] + [dict(x) for x in nx]})
        inputs += [x for x in ins_in if x not in inputs]
    analyses = [{"name": f"{x.get('role')}: {x.get('name') or 'entry'}", "section": x["reference"]}
                for x in _links(meta) if x.get("role") == "analysis"]
    for a in analyses:
        tasks.append({"m_def": "nomad.datamodel.metainfo.workflow.Task", "name": a["name"],
                      "inputs": [{"name": "ELN entry", "section": meas}] + [dict(x) for x in all_nx],
                      "outputs": [dict(a)]})
    inputs += [{"name": f"earlier: {x.get('name') or 'measurement'}", "section": x["reference"]}
               for x in _links(meta) if x.get("role") in ("measurement", "protocol")]
    outputs = [{"name": "ELN entry", "section": meas}] + all_nx + analyses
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
        meths = [x for x in d.get("methods") or [] if isinstance(x, dict)]
        for r in ok:
            c = r.get("card")
            if isinstance(c, int) and 0 <= c < len(meths):
                meths[c]["nexus_files"] = list(dict.fromkeys((meths[c].get("nexus_files") or []) + [r["output"]]))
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


def meta_from_archive(arch, resolve=None, profile=None, form=None):
    """Metadata of an ELN entry of the Data Assistant (or of EMingest) -- to reuse it or to add data to it.
    ``form``: the content of its ``<name>.data_assistant.yaml`` (the whole form), if there is one."""
    if isinstance(form, dict) and isinstance(form.get("data_assistant_form"), dict):
        return model.normalize(form["data_assistant_form"])
    d = (arch or {}).get("data") or {}
    if d.get("m_def") == emeln.PLUGIN_SECTION:
        m = emeln.meta_from_archive(arch, resolve=resolve)
        m.setdefault("source", {})["technique"] = "em"
        return model.normalize(m)
    m = emeln.meta_from_archive({"data": dict(d, m_def=emeln.PLUGIN_SECTION)}, resolve=resolve)
    m.update(nexus={}, links=[])
    m["sample"].pop("thickness_unit", None)
    for x in d.get("references") or []:
        if isinstance(x, dict) and (x.get("reference") or x.get("url")):
            y = {k: x.get(k) for k in ("name", "role", "note") if x.get(k)}
            y["reference"] = x.get("reference") or x.get("url")
            m["links"].append(y)
    m["steps"] = [{k: x.get(k) for k in ("name", "start_time", "end_time", "comment", "attachments", "iri")
                   if x.get(k)} for x in d.get("steps") or [] if isinstance(x, dict)]
    m.setdefault("source", {})
    for k in ("status", "technique", "definition"):
        if d.get(k):
            m["source"][k] = d[k]
    m = model.normalize(m)
    meths = [x for x in d.get("methods") or [] if isinstance(x, dict)]
    if meths:
        m["instruments"] = []
        for x in meths:
            tech = x.get("technique") if x.get("technique") in tq.TECHNIQUES or x.get("technique") == model.CUSTOM \
                else "generic"
            ins = model.new_instrument(tech, x.get("definition") or "")
            for k in ("method", "method_iri", "instrument_type", "instrument_type_iri"):
                if x.get(k):
                    ins[k] = x[k]
            if x.get("instrument") and not str(x["instrument"]).startswith(UP):
                ins["link"] = {"name": x.get("name"), "reference": x["instrument"], "role": "instrument"}
            m["instruments"].append(ins)
        m = model.mirrors(m)
    return m


class ElnModule:
    """The functions of :mod:`emingest.eln` that the app calls, for one technique (profile)."""

    PLUGIN_SECTION = MEASUREMENT
    UP = UP

    def __init__(self, profile):
        self.profile = profile

    def write_eln(self, folder, name, meta, files, prefix="", schema="plugin", results=(), previous=None):
        return write_dataset(folder, name, meta, files, prefix=prefix, schema=schema, results=results,
                             previous=previous)

    def meta_from_archive(self, arch, resolve=None, form=None):
        return meta_from_archive(arch, resolve=resolve, form=form)

    add_results = staticmethod(add_results)
    write_conversion = staticmethod(write_conversion)
    preview_svg = staticmethod(preview_svg)
    workflow_svg = staticmethod(workflow_svg)
    instrument_lab_id = staticmethod(instrument_lab_id)
    _ref_path = staticmethod(_ref_path)
