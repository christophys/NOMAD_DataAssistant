# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""A data set of any technique for NOMAD: ELN entries + ELN file of the reader (+ NeXus files if converted here)
-- the functions of :mod:`emingest.ingest` for one technique.

Layout in the upload (as EMingest): the NeXus files (the main data), the ELN entry, ``<name>.eln_data.yaml`` and
the conversion record in the data set's folder; the original data files in ``<folder>/original_data``.  A data set
without data files is an ELN entry only; data are added to it later with the same name and folder
(``previous``: the archive of the existing entry, whose data files and results are kept).
"""
from __future__ import annotations

import os

from emingest import formats as emf
from emingest import ingest as eming

from . import convert as dcv
from . import eln as deln
from . import profile as dprof

ACTION_ID = "data_assistant_nomad.actions:data_assistant_conversion"
META_SUFFIXES = eming.META_SUFFIXES
ORIGINALS = eming.ORIGINALS
StoppedError = eming.StoppedError
_join = eming._join

# EM sessions (eLabFTW import of tab 3) work as in EMingest
inspect_files = eming.inspect_files
flag_window = eming.flag_window
collect_session_files = eming.collect_session_files
ingest_session = eming.ingest_session
ingest_sessions = eming.ingest_sessions
upload_dataset = eming.upload_dataset


class Ingest:
    """A data set with any number of instruments (techniques): each instrument's files are converted with its
    technique, definition and eln_data.yaml (:mod:`data_assistant.model`)."""
    ACTION_ID = ACTION_ID
    META_SUFFIXES = META_SUFFIXES
    ORIGINALS = ORIGINALS
    StoppedError = StoppedError

    def __init__(self, technique="", nxdl="", config=""):
        self.technique, self.nxdl, self.config = technique, nxdl, config
        self.eln = deln.ElnModule(None)
        self.previous = None              # archive of an existing entry the data are added to

    # the EM functions
    inspect_files = staticmethod(inspect_files)
    flag_window = staticmethod(flag_window)
    collect_session_files = staticmethod(collect_session_files)
    ingest_session = staticmethod(ingest_session)
    ingest_sessions = staticmethod(ingest_sessions)
    upload_dataset = staticmethod(upload_dataset)

    def _prepare_meta(self, meta, data):
        """The metadata as lists; without instruments, one of the technique given to the constructor (if any) for
        all data files."""
        from . import model
        m = model.normalize(meta)
        if not m["instruments"] and self.technique and data:
            m["instruments"] = [model.new_instrument(self.technique, self.nxdl)]
        if len(m["instruments"]) == 1 and data and not m["instruments"][0].get("files") and \
                not m["instruments"][0].get("files_manual"):
            m["instruments"][0]["files"] = [f["name"] for f in data]
        return model.mirrors(m)

    def build_dataset(self, files, meta, name, folder, out, schema="plugin", conversion="none", max_gb=None,
                      callback=None, originals=ORIGINALS, stop=None, rename=None, readmes=None):
        from . import model
        os.makedirs(out, exist_ok=True)
        originals = str(originals or "").strip().strip("/")
        if ".." in originals.split("/"):
            raise ValueError("invalid name of the folder for the original data")
        data = [f for f in files if not f["name"].lower().endswith(META_SUFFIXES)]
        meta = self._prepare_meta(meta, data)

        def at_top(f):
            return conversion == "none" and f["name"].lower().endswith(emf.NEXUS_SUFFIXES)

        if conversion != "local" and not originals and any(not f.get("nomad_path") and not at_top(f) for f in data):
            raise ValueError("the original data must be uploaded for the conversion on NOMAD (or without "
                             "conversion)")
        rename = {p: n for p, n in (rename or {}).items() if n}

        def new_name(f):
            if f.get("nomad_path"):
                return f["name"]
            return emf.nexus_safe_name(rename.get(f["path"]) or f["name"])

        def in_upload(f):
            if f.get("nomad_path"):
                return f["nomad_path"].strip("/")
            if at_top(f):
                return _join(folder, new_name(f))
            return _join(folder, originals, new_name(f)) if originals else ""

        def note(f):
            n = new_name(f)
            return "; ".join(x for x in (f.get("note"), f"original name: {f['name']}" if n != f["name"] else "") if x)
        flist = [dict(path=in_upload(f) or new_name(f), name=f["name"], kind=f.get("kind_user") or f.get("kind"),
                      format=f.get("format"), shape=f.get("shape"), size=f.get("size"), note=note(f),
                      uploaded=bool(in_upload(f))) for f in data]
        paths = self.eln.write_eln(out, name, meta, flist, prefix=folder, schema=schema, previous=self.previous)
        items = [(f["path"], new_name(f) if at_top(f) else _join(originals, new_name(f))) for f in data
                 if (originals or at_top(f)) and not f.get("nomad_path")]
        for rel, text in (readmes or {}).items():
            if ".." in rel.split("/") or (rel.split("/")[0] == originals and not originals):
                continue
            loc = os.path.join(out, "readme", *rel.split("/"))
            os.makedirs(os.path.dirname(loc), exist_ok=True)
            with open(loc, "w", encoding="utf-8") as fh:
                fh.write(text)
            items.append((loc, rel))
        items += [(p, os.path.basename(p)) for p in dict.fromkeys(paths.values())]
        by_name = {f["name"]: f for f in data}
        jobs = []
        for i, ins in enumerate(meta["instruments"]):
            fs = [by_name[n] for n in ins.get("files") or [] if n in by_name and not at_top(by_name[n])]
            if fs and model.converts(ins):
                tech, nxdl = model.converter_args(ins)
                jobs.append({"card": i, "technique": tech, "nxdl": nxdl, "files": fs,
                             "eln_data": paths.get(f"eln_data_{i}", "")})
        rec, workflow = [], None
        if conversion == "local" and jobs:
            nxdir = os.path.join(out, "nexus")
            by_local = {f["path"]: in_upload(f) or new_name(f) for f in data}
            results = []
            for j in jobs:
                cv = dcv.Converter(j["technique"], j["nxdl"], self.config)
                rs = cv.convert_all([f["path"] for f in j["files"]], j["eln_data"], nxdir, callback=callback,
                                    max_gb=max_gb, stop=stop, rename=rename)
                for r in rs:
                    r["card"] = j["card"]
                results += rs
                if stop and stop():
                    raise StoppedError("conversion stopped: nothing was uploaded")
            items += [(r["output"], os.path.basename(r["output"])) for r in results if r["status"] == "ok"]
            rec = [dict(r, inputs=[by_local.get(p, p) for p in r["inputs"]],
                        output=_join(folder, os.path.basename(r["output"]))) for r in results]
            for r in rec:
                r.pop("log", None)
            self.eln.write_eln(out, name, meta, flist, prefix=folder, schema=schema, results=rec,
                               previous=self.previous)
            arch = self.eln.write_conversion(out, name, rec, [x["path"] for x in flist if x["uploaded"]],
                                             prefix=folder, eln_entry=f"{folder}/{name}.archive.yaml",
                                             schema=schema)
            items += [(p, os.path.basename(p)) for p in arch.values()]
            workflow = arch["workflow"]
        return {"name": name, "folder": folder, "items": items, "results": rec, "workflow": workflow, "meta": meta,
                "out": out, "data_paths": [in_upload(f) for f in data if in_upload(f)], "originals": originals,
                "data_map": {f["name"]: in_upload(f) for f in data if in_upload(f)},
                "jobs": [{"card": j["card"], "technique": j["technique"], "nxdl": j["nxdl"],
                          "files": [in_upload(f) for f in j["files"] if in_upload(f)],
                          "eln_data": _join(folder, os.path.basename(j["eln_data"])) if j["eln_data"] else ""}
                         for j in jobs]}

    def action_input(self, ds, upload_id, max_gb=20.0):
        d = eming.action_input(ds, upload_id, max_gb)
        jobs = [j for j in ds.get("jobs") or [] if j.get("files")]
        d["jobs"] = jobs                  # [] : nothing to convert (the app does not start the action)
        if jobs:
            d["files"] = [p for j in jobs for p in j["files"]]
            d["eln_data"] = jobs[0]["eln_data"]
            d["technique"], d["nxdl"] = jobs[0]["technique"], jobs[0]["nxdl"]
        return d

    def start_action(self, client, ds, upload_id, max_gb=20.0):
        return client.start_action(ACTION_ID, self.action_input(ds, upload_id, max_gb))
