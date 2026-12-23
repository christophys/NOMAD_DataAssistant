# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""NOMAD entries for the ELN functions: search the entries the user can see (samples, instruments, measurements
...), the references to them, their archives, and the ELN entries of a project (overview, adding data later)."""
from __future__ import annotations

import json
import re

import yaml

# NOMAD base sections (and the sections of the plugins that extend them) per kind of entry
SECTIONS = {
    "sample": ["CompositeSystem", "ELNSample", "DataAssistantSample", "TEMSample", "PureSubstance", "System"],
    "parent sample": ["CompositeSystem", "ELNSample", "DataAssistantSample", "TEMSample", "PureSubstance", "System"],
    "instrument": ["Instrument", "ELNInstrument", "DataAssistantInstrument", "TEMInstrument"],
    "measurement": ["Measurement", "ELNMeasurement", "DataAssistantMeasurement", "ELNTEMExperiment"],
    "analysis": ["Analysis", "ELNAnalysis", "DataAssistantConversion", "TEMConversion"],
    "protocol": ["Process", "ELNProcess", "Experiment", "ELNExperiment", "Activity"],
    "publication": [],
    "other": [],
}
MEASUREMENTS = ["DataAssistantMeasurement", "ELNTEMExperiment", "ELNMeasurement"]
_REF = re.compile(r"\.\./uploads/([^/]+)/archive/([^#]+)")
_GUI = re.compile(r"/uploads?/(?:upload/)?id/([\w-]+)/entry/id/([\w-]+)")


def reference(upload_id, entry_id):
    return f"../uploads/{upload_id}/archive/{entry_id}#/data"


def parse_reference(text):
    """(upload_id, entry_id) of a reference or of a NOMAD GUI / API link of an entry; (None, None) if none."""
    s = str(text or "").strip()
    m = _REF.search(s) or _GUI.search(s)
    if m:
        return m.group(1), m.group(2)
    m = re.search(r"/entries/([\w-]+)", s)
    if m:
        return None, m.group(1)
    return None, None


def _query(client, query, page_size=100, include=None, order_by="upload_create_time", owner="visible"):
    body = {"owner": owner, "query": query,
            "pagination": {"page_size": page_size, "order_by": order_by, "order": "desc"},
            "required": {"include": include or ["entry_id", "upload_id", "mainfile", "entry_name", "entry_type",
                                                 "results.eln", "upload_create_time", "entry_create_time"]}}
    r = client._req("POST", "/entries/query", data=json.dumps(body).encode(), ctype="application/json")
    return [d for d in r.get("data") or [] if isinstance(d, dict)]


def _row(d):
    eln = ((d.get("results") or {}).get("eln") or {})
    return {"entry_id": d.get("entry_id"), "upload_id": d.get("upload_id"), "mainfile": d.get("mainfile"),
            "name": d.get("entry_name") or (eln.get("names") or [None])[0] or d.get("mainfile"),
            "entry_type": d.get("entry_type") or "", "lab_ids": eln.get("lab_ids") or [],
            "sections": eln.get("sections") or [], "methods": eln.get("methods") or [],
            "tags": eln.get("tags") or [], "created": d.get("entry_create_time") or d.get("upload_create_time"),
            "reference": reference(d.get("upload_id"), d.get("entry_id"))}


def search(client, text="", kind="sample", upload_id="", page_size=200, limit=50):
    """Entries the user can see of a kind (base sections, :data:`SECTIONS`) whose name, file or lab ID contains
    ``text`` (case ignored), newest first."""
    q = {}
    secs = SECTIONS.get(kind) or []
    if secs:
        q["results.eln.sections:any"] = secs
    if upload_id:
        q["upload_id"] = upload_id
    rows = [_row(d) for d in _query(client, q, page_size=page_size)]
    t = str(text or "").strip().lower()
    if t:
        rows = [r for r in rows if t in " ".join([str(r["name"]), str(r["mainfile"]), *map(str, r["lab_ids"])]).lower()]
    return rows[:limit]


def project_entries(client, upload_id):
    """The measurement entries (ELN entries of data sets) of a project."""
    return search(client, "", "measurement", upload_id=upload_id, page_size=200, limit=200)


def archive(client, ref, upload_id=None):
    """The archive (dict with 'data' ...) of a referenced entry, or None.  References into the same upload
    (``../upload/archive/mainfile/<path>``) need ``upload_id``."""
    s = str(ref or "")
    try:
        if s.startswith("../upload/archive/mainfile/") and upload_id:
            path = s.split("../upload/archive/mainfile/", 1)[1].split("#")[0]
            raw = client._req("GET", f"/uploads/{upload_id}/raw/{client._qp(path)}", raw=True)
            return yaml.safe_load(raw.decode("utf-8")) or {}
        _u, eid = parse_reference(s)
        if not eid:
            return None
        r = client._req("GET", f"/entries/{eid}/archive")
        return ((r.get("data") or {}).get("archive")) or None
    except Exception:  # noqa: BLE001
        return None


def raw_archive(client, upload_id, mainfile):
    """The ELN file itself (``*.archive.yaml``) of an entry, as written (to add data to it)."""
    raw = client._req("GET", f"/uploads/{upload_id}/raw/{client._qp(mainfile)}", raw=True)
    return yaml.safe_load(raw.decode("utf-8")) or {}


def describe(row):
    lab = f" [{', '.join(row['lab_ids'][:2])}]" if row.get("lab_ids") else ""
    typ = (row.get("entry_type") or "").split(".")[-1]
    return f"{row['name']}{lab} — {typ} ({str(row.get('created') or '')[:10]})"


def sample_meta(arch):
    """Sample fields of the form from a sample entry (CompositeSystem and its subclasses)."""
    d = (arch or {}).get("data") or {}
    out = {}
    for k, v in (("name", d.get("name")), ("identifier_sample", d.get("lab_id")),
                 ("chemical_formula", d.get("chemical_formula")), ("physical_form", d.get("physical_form")),
                 ("preparation_date", d.get("datetime")), ("history", d.get("description"))):
        if v not in (None, ""):
            out[k] = v
    els = [c.get("element") for c in d.get("elemental_composition") or [] if isinstance(c, dict) and c.get("element")]
    if els:
        out["atom_types"] = ", ".join(els)
    if "is_simulation" in d:
        out["is_simulation"] = bool(d["is_simulation"])
    return out


def instrument_meta(arch):
    """(instrument fields, technique fields {key: value}, technique) of an instrument entry."""
    d = (arch or {}).get("data") or {}
    out = {}
    for k, v in (("name", d.get("name")), ("identifier", d.get("lab_id")), ("vendor", d.get("vendor")),
                 ("model", d.get("model")), ("serial_number", d.get("serial_number")),
                 ("location", d.get("location"))):
        if v not in (None, ""):
            out[k] = v
    settings = {x.get("name"): x.get("value") for x in d.get("settings") or [] if isinstance(x, dict) and x.get("name")}
    return out, settings, d.get("technique") or ""
