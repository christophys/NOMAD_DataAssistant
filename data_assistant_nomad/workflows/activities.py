# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Activities of the conversion action of the Data Assistant (CPU task queue).

* ``stage_conversion``   checks access, finds the technique (eln_data.yaml or files), the data files, the
  eln_data.yaml, the ELN entry and the config file; files are used in place where possible, else copied
* ``convert_files``      one pynxtools conversion per file group in a child process (:class:`data_assistant.convert.
  Converter`), conversion record + workflow archives; heartbeats, stops when the action is cancelled
* ``publish_conversion`` adds the NeXus files and the archives to the upload
"""
import os
import posixpath
import shutil
import tempfile
import time

from temporalio import activity
from temporalio.exceptions import ApplicationError

from emingest_nomad.workflows.activities import Heartbeat, _join, _safe
from emingest_nomad.workflows.backend import get_backend

from .models import ConversionInput, ConversionResult, StagedConversion

PREFIX = "data_assistant_action_"


def _technique_of(eln_local, files):
    """(technique, nxdl) from the data_assistant block of the eln_data.yaml, else from the files."""
    import yaml

    from data_assistant import techniques as tq
    if eln_local:
        try:
            with open(eln_local, encoding="utf-8") as f:
                d = yaml.safe_load(f) or {}
            da = d.get("data_assistant") or {}
            if da.get("technique") in tq.TECHNIQUES:
                return da["technique"], da.get("nxdl") or ""
            if "entry" in d and "sample" in d and "instrument" in d and not da:
                return "em", "NXem"                       # an eln_data.yaml of EMingest
        except Exception:  # noqa: BLE001
            pass
    return tq.best(files) or "generic", ""


@activity.defn
def stage_conversion(data: ConversionInput) -> StagedConversion:
    import yaml

    from data_assistant.convert import Converter

    be = get_backend()
    be.check_access(data.upload_id, data.user_id)
    uid = data.upload_id
    folder = _safe(data.folder)
    if data.output_folder:
        out_folder = _safe(data.output_folder)
    elif posixpath.basename(folder) == "original_data":
        out_folder = posixpath.dirname(folder)
    else:
        out_folder = folder
    if data.files:
        files = [_safe(f) for f in data.files]
        missing = [f for f in files if not be.is_file(uid, f)]
        if missing:
            raise ApplicationError(f"not found in the upload: {', '.join(missing[:5])}", non_retryable=True)
    else:
        try:
            files = [_join(folder, n) for n, is_file in be.listdir(uid, folder) if is_file]
        except Exception as e:  # noqa: BLE001
            raise ApplicationError(f"folder {folder!r} not found in the upload: {e}", non_retryable=True) from e
    eln_data = _safe(data.eln_data) if data.eln_data else ""
    if not eln_data:
        cands = [f for f in files if f.lower().endswith(("eln_data.yaml", "eln_data.yml"))]
        bases = [posixpath.dirname(files[0])] if data.files and files else [folder]
        if posixpath.basename(bases[0]) == "original_data":
            bases.append(posixpath.dirname(bases[0]))
        for base in [b for b in bases if b != folder or data.files] + [out_folder]:
            if cands:
                break
            try:
                cands = [_join(base, n) for n, f in be.listdir(uid, base) if f and n.lower().endswith("eln_data.yaml")]
            except Exception:  # noqa: BLE001
                cands = []
        eln_data = sorted(cands)[0] if cands else ""
    elif not be.is_file(uid, eln_data):
        raise ApplicationError(f"{eln_data!r} not found in the upload", non_retryable=True)
    work = tempfile.mkdtemp(prefix=PREFIX, dir=be.tmp_root())
    try:
        eln_local = be.local_path(uid, eln_data, os.path.join(work, "meta")) if eln_data else ""
        technique, nxdl = (data.technique, data.nxdl) if data.technique not in ("", "auto") else \
            _technique_of(eln_local, files)
        if data.technique not in ("", "auto") and not nxdl and eln_local:
            nxdl = _technique_of(eln_local, files)[1]
        jobs = data.jobs or [{"files": [f for f in files], "technique": technique, "nxdl": data.nxdl or nxdl,
                              "eln_data": eln_data, "card": 0}]
        groups, gjobs, nxdl0 = [], [], ""
        for j in jobs:
            jt = j.get("technique") or technique
            cv = Converter(jt, j.get("nxdl") or (nxdl if jt == technique else ""))
            nxdl0 = nxdl0 or cv.nxdl
            jf = [_safe(f) for f in j.get("files") or []]
            je = _safe(j["eln_data"]) if j.get("eln_data") else eln_data
            jl = eln_local if je == eln_data else (be.local_path(uid, je, os.path.join(work, "meta")) if je else "")
            for g in cv.group_files([f for f in jf if cv.convertible(f) or cv.formats_sidecar(f)]):
                groups.append(g)
                gjobs.append({"technique": jt, "nxdl": cv.nxdl, "eln_local": jl, "card": int(j.get("card") or 0)})
        if not groups:
            raise ApplicationError(f"no data files of the technique {technique!r}" +
                                   (f" in folder {folder!r}" if not data.files else ""), non_retryable=True)
        local = {}
        for g in groups:
            for p in g:
                local[p] = be.local_path(uid, p, os.path.join(work, "in"))
        cfg = be.local_path(uid, _safe(data.config), os.path.join(work, "meta")) if data.config else ""
        name = data.name or (os.path.basename(eln_data)[: -len("eln_data.yaml")].rstrip("._-") if eln_data else "") \
            or (posixpath.basename(folder) if folder else "data")
        eln_entry = _safe(data.eln_entry) if data.eln_entry else ""
        if not eln_entry and eln_data:
            cand = eln_data[: -len("eln_data.yaml")].rstrip(".") + ".archive.yaml"
            if cand != ".archive.yaml" and be.is_file(uid, cand):
                eln_entry = cand
        data_files = []
        if eln_entry:
            try:
                with open(be.local_path(uid, eln_entry, os.path.join(work, "meta")), encoding="utf-8") as f:
                    d = (yaml.safe_load(f) or {}).get("data") or {}
                data_files = [x.get("file") for x in d.get("data_files") or [] if x.get("file")]
            except Exception:  # noqa: BLE001
                data_files = []
        return StagedConversion(work_dir=work, technique=gjobs[0]["technique"], nxdl=nxdl0, config_local=cfg,
                                groups=groups, group_jobs=gjobs,
                                local=local, eln_data=eln_data, eln_data_local=eln_local, eln_entry=eln_entry,
                                data_files=data_files, output_folder=out_folder, name=name,
                                prefix=posixpath.dirname(eln_entry) if eln_entry else folder)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _eln_module(technique):
    if technique == "em":
        from emingest import eln
        return eln
    from data_assistant import eln
    return eln


@activity.defn
def convert_files(args: list) -> dict:
    """args: [ConversionInput, StagedConversion] (as dicts).  Returns dict(nexus=[local], archives=[local],
    results=[...] with paths in the upload)."""
    from data_assistant.convert import Converter

    data, st = ConversionInput.model_validate(args[0]), StagedConversion.model_validate(args[1])
    out_dir = os.path.join(st.work_dir, "out")
    os.makedirs(out_dir, exist_ok=True)
    gj = st.group_jobs or [{"technique": st.technique, "nxdl": st.nxdl, "eln_local": st.eln_data_local, "card": 0}
                           for _g in st.groups]
    eln = _eln_module("")              # the conversion record of the Data Assistant (also for EM files)
    names = Converter(st.technique, st.nxdl).output_names(st.groups)
    results, nexus = [], []
    t_end = time.time() + data.timeout_hours * 3600
    with Heartbeat() as hb:
        for i, (g, n, j) in enumerate(zip(st.groups, names, gj)):
            if hb.stopped():
                raise InterruptedError("cancelled")
            if time.time() > t_end:
                results.append({"inputs": g, "output": _join(st.output_folder, n), "status": "skipped",
                                "message": "time limit of the action reached", "warnings": 0, "runtime_s": 0,
                                "card": j["card"]})
                continue
            hb.msg = f"converting {i + 1} of {len(st.groups)}: {os.path.basename(g[0])}"
            cv = Converter(j["technique"], j["nxdl"], st.config_local)
            r = cv.convert_group([st.local[p] for p in g], j["eln_local"] or None, os.path.join(out_dir, n),
                                 isolate=True, timeout=data.timeout_minutes_per_file * 60, max_gb=data.max_file_gb)
            if r["status"] == "ok":
                nexus.append(r["output"])
            r["inputs"], r["output"], r["card"] = list(g), _join(st.output_folder, n), j["card"]
            r.pop("log", None)
            results.append(r)
    arch = eln.write_conversion(os.path.join(st.work_dir, "archives"), st.name, results,
                                st.data_files or [p for g in st.groups for p in g], prefix=st.prefix,
                                eln_entry=st.eln_entry)
    archives = list(arch.values())
    if st.eln_entry:
        try:
            src = get_backend().local_path(data.upload_id, st.eln_entry, os.path.join(st.work_dir, "meta"))
            upd = eln.add_results(src, os.path.join(st.work_dir, "archives", os.path.basename(st.eln_entry)), results)
            if upd:
                archives.append(upd)
        except Exception:  # noqa: BLE001
            pass
    return {"nexus": nexus, "archives": archives, "results": results}


@activity.defn
def publish_conversion(args: list) -> ConversionResult:
    data, st, out = ConversionInput.model_validate(args[0]), StagedConversion.model_validate(args[1]), dict(args[2])
    be = get_backend()
    be.add_file_groups(data.upload_id, [(out["nexus"], st.output_folder), (out["archives"], st.prefix)])
    res = out["results"]
    written = [_join(st.output_folder, os.path.basename(f)) for f in out["nexus"]] + \
              [_join(st.prefix, os.path.basename(f)) for f in out["archives"]]
    n = {s: sum(1 for r in res if r["status"] == s) for s in ("ok", "failed", "skipped")}
    defs = ", ".join(sorted({r.get("nxdl") or st.nxdl for r in res if r.get("status") == "ok"})) or st.nxdl
    msg = f"{n['ok']} of {len(res)} file group(s) converted to NeXus ({defs}) into {st.output_folder or 'the root'}"
    if n["failed"]:
        msg += "; failed: " + ", ".join(f"{os.path.basename(r['inputs'][0])} ({r['message']})"
                                         for r in res if r["status"] == "failed")
    if n["skipped"]:
        msg += f"; skipped: {n['skipped']}"
    return ConversionResult(upload_id=data.upload_id, files=written, converted=n["ok"], failed=n["failed"],
                            skipped=n["skipped"], details=res, message=msg)


@activity.defn
def cleanup_conversion(work_dir: str) -> None:
    if work_dir and os.path.basename(work_dir).startswith(PREFIX):
        shutil.rmtree(work_dir, ignore_errors=True)
