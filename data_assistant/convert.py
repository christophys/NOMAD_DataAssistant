# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Conversion of data files of any technique to NeXus with pynxtools.

Route of a conversion (written to the log as ``data assistant: route=<route> reader=<reader>``):

* ``em``       electron microscopy: EMingest (reader ``tem``: pynxtools-em, rosettasciio fallback), NXem;
* ``plugin``   the reader of the technique's pynxtools plugin (most of them MultiFormatReaders), with the ELN file
               of the form and -- if the technique needs one -- its default config file; values of the form that
               the reader does not write go into the file all the same (:func:`data_assistant.reader.with_nexus_values`);
* ``fallback`` the plugin could not read the file (or wrote no data): the MultiFormatReader ``assistant``
               (:mod:`data_assistant.reader`) writes the data as NXdata and the metadata of the form, for the same
               application definition.

Each conversion runs in a child process (memory is given back, a crash or time-out does not stop the others)::

    python -m data_assistant.convert --technique xps --nxdl NXxps --eln x.eln_data.yaml --out x.nxs data.vms
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time

from emingest import convert as emcv
from emingest import formats as emf

from . import techniques as tq

META_SUFFIXES = ("eln_data.yaml", "eln_data.yml", ".archive.yaml", ".archive.json")
CONFIG_SUFFIXES = (".json",)


def _patch():
    import pynxtools.dataconverter.convert as pc
    if getattr(pc.get_reader, "_data_assistant", False):
        return pc
    orig = pc.get_reader

    def get_reader(name):
        if name == "assistant":
            from .reader import AssistantReader
            return AssistantReader
        if name.startswith("da:"):
            from .reader import with_nexus_values
            return with_nexus_values(orig(name[3:]))
        return orig(name)
    get_reader._data_assistant = True
    pc.get_reader = get_reader
    return pc


def _has_data(path):
    """The NeXus file has an NXentry with an NXdata group holding data."""
    import h5py
    try:
        with h5py.File(path, "r") as f:
            found = []

            def visit(_n, obj):
                if isinstance(obj, h5py.Group) and obj.attrs.get("NX_class") in (b"NXdata", "NXdata"):
                    if any(isinstance(obj[k], h5py.Dataset) and obj[k].size > 1 for k in obj):
                        found.append(1)
            f.visititems(visit)
            return bool(found)
    except Exception:  # noqa: BLE001
        return False


def convert_in_process(files, technique, nxdl, eln_yaml, output, config=None):
    """One conversion in this process; returns the route ('em' | 'plugin' | 'fallback')."""
    t = tq.get(technique)
    files = [str(f) for f in files]
    if technique == "em":
        print("data assistant: route=em reader=tem")
        emcv.convert_in_process(files, eln_yaml, output)
        return "em"
    pc = _patch()
    nxdl = nxdl or t.default_nxdl
    os.environ["DATA_ASSISTANT_NXDL"] = nxdl
    cfg = config or (t.config_path() if t.config else "")
    extra = ([eln_yaml] if eln_yaml else [])
    if t.reader != "assistant":
        own = any(f.lower().endswith((".json", ".oasis.specific.yaml")) for f in files)
        inputs = files + extra + ([cfg] if cfg and not own else [])
        try:
            pc.convert(input_file=tuple(inputs), reader=f"da:{t.reader}", nxdl=nxdl, output=output)
            if _has_data(output):
                print(f"data assistant: route=plugin reader={t.reader}")
                return "plugin"
            reason = "the reader wrote no data"
        except Exception as e:  # noqa: BLE001
            reason = f"{type(e).__name__}: {str(e)[:200]}".replace("\n", " ")
        if os.path.isfile(output):
            os.remove(output)
        print(f"data assistant: route=fallback reader=assistant reason={reason}")
    else:
        print("data assistant: route=plugin reader=assistant")
    inputs = files + extra + ([config] if config else [])
    pc.convert(input_file=tuple(inputs), reader="assistant", nxdl=nxdl, output=output)
    return "fallback" if t.reader != "assistant" else "plugin"


def reader_of(log):
    m = re.search(r"data assistant: route=(\w+) reader=([\w-]+)(?: reason=(.*))?", log or "")
    if not m:
        return emcv.reader_of(log)
    r = {"route": m.group(1), "reader": m.group(2), "fallback_reason": (m.group(3) or "").strip()}
    if r["route"] == "em":
        r.update({k: v for k, v in emcv.reader_of(log).items() if k != "route"}, route="em")
    return r


def _summary(log):
    warn = [ln for ln in log.splitlines() if "WARNING" in ln and "/profiling/" not in ln]
    err = [ln for ln in log.splitlines() if re.search(r"\bERROR\b|Traceback|Error:", ln)]
    return warn, err


class Converter:
    """The conversion functions of :mod:`emingest.convert` for one technique and definition."""

    def __init__(self, technique="generic", nxdl="", config=""):
        self.tech = tq.get(technique)
        self.nxdl = nxdl or self.tech.default_nxdl
        self.config = config

    # which files are converted
    def convertible(self, path):
        n = path.lower()
        if n.endswith(META_SUFFIXES + emf.NEXUS_SUFFIXES + (".eln", "readme.md", ".yaml", ".yml", ".md")):
            return False
        if self.tech.id == "em":
            return emcv.convertible(path)
        if n.endswith(CONFIG_SUFFIXES) and self.tech.id not in ("xas", "mpes"):
            return False
        if n.endswith(self.tech.extensions):
            return True
        return n.endswith(tq.TECHNIQUES["generic"].extensions)

    def formats_sidecar(self, path):
        """A side file converted with its data file (EM: .mdoc, .hdr, the .json of Nion data ...)."""
        return emf.is_sidecar(path) if self.tech.id == "em" else False

    def group_files(self, paths):
        if self.tech.id == "em":
            return [g for g in emf.group_files(paths) if emcv.convertible(g[0])]
        data = [p for p in paths if self.convertible(p)]
        if self.tech.multi and data:
            return [data]
        return [[p] for p in data]

    def output_names(self, groups, suffix=".nxs", rename=None):
        return emcv.output_names(groups, suffix=suffix, rename=rename)

    def convert_group(self, files, eln_yaml, output, isolate=True, timeout=None, max_gb=None, stop=None):
        if self.tech.id == "em":
            r = emcv.convert_group(files, eln_yaml, output, isolate=isolate, timeout=timeout, max_gb=max_gb,
                                   stop=stop)
            r.setdefault("route", "em")
            return r
        files = [str(f) for f in files]
        output = os.path.join(os.path.dirname(output), emf.nexus_safe_name(os.path.basename(output)))
        res = {"inputs": files, "output": output, "status": "failed", "message": "", "warnings": 0, "log": "",
               "runtime_s": 0.0, "technique": self.tech.id, "nxdl": self.nxdl}
        size = sum(os.path.getsize(f) for f in files if os.path.isfile(f))
        if max_gb and size > max_gb * 1e9:
            res.update(status="skipped", message=f"{size / 1e9:.1f} GB > limit of {max_gb} GB: not converted")
            return res
        os.makedirs(os.path.dirname(os.path.abspath(output)) or ".", exist_ok=True)
        t0 = time.time()
        if isolate:
            cmd = [sys.executable, "-m", "data_assistant.convert", "--technique", self.tech.id, "--nxdl", self.nxdl,
                   "--out", output] + (["--eln", eln_yaml] if eln_yaml else []) + \
                  (["--config", self.config] if self.config else []) + files
            env = dict(os.environ)
            here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            env["PYTHONPATH"] = here + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            rc, log, why = emcv._run(cmd, env, timeout=timeout, stop=stop)
            ok = rc == 0 and not why and os.path.isfile(output)
            if why == "timeout":
                log = f"time-out after {timeout} s\n" + log
            elif why == "stopped":
                if os.path.isfile(output):
                    os.remove(output)
                res.update(status="stopped", message="stopped by the user", log=log[-20000:],
                           runtime_s=round(time.time() - t0, 1))
                return res
        else:
            import contextlib
            import io
            buf = io.StringIO()
            h = logging.StreamHandler(buf)
            h.setLevel(logging.INFO)
            loggers = [logging.getLogger(n) for n in ("pynxtools", "")]
            for lg in loggers:
                lg.addHandler(h)
            try:
                with contextlib.redirect_stdout(buf):
                    convert_in_process(files, self.tech.id, self.nxdl, eln_yaml, output, self.config or None)
                ok = True
            except Exception as e:  # noqa: BLE001
                buf.write(f"ERROR {type(e).__name__}: {e}\n")
                ok = False
            finally:
                for lg in loggers:
                    lg.removeHandler(h)
            log = buf.getvalue()
        warn, err = _summary(log)
        res.update(log=log[-20000:], warnings=len(warn), runtime_s=round(time.time() - t0, 1), **reader_of(log))
        if ok:
            res.update(status="ok", message=f"{len(warn)} validation warning(s)" if warn else "valid")
            if res.get("route") == "fallback":
                res["message"] += f"; generic reader ({res.get('fallback_reason')})"
        else:
            res.update(message=(err[-1] if err else log.strip().splitlines()[-1] if log.strip() else "failed")[:300])
            if os.path.isfile(output):
                os.remove(output)
        return res

    def convert_all(self, paths, eln_yaml, out_dir, callback=None, stop=None, isolate=True, timeout=None,
                    max_gb=None, only=None, rename=None):
        groups = self.group_files(paths)
        if only:
            sel = {os.path.basename(x) for x in only}
            groups = [g for g in groups if os.path.basename(g[0]) in sel]
        names = self.output_names(groups, rename=rename)
        results = []
        for i, (g, n) in enumerate(zip(groups, names)):
            if stop and stop():
                break
            if callback:
                callback(i, len(groups), os.path.basename(g[0]))
            results.append(self.convert_group(g, eln_yaml, os.path.join(out_dir, n), isolate=isolate,
                                              timeout=timeout, max_gb=max_gb, stop=stop))
            if results[-1]["status"] == "stopped":
                break
        if callback:
            callback(len(groups), len(groups), "")
        return results


def main(argv=None):
    ap = argparse.ArgumentParser(description="data files -> NeXus (pynxtools; Data Assistant)")
    ap.add_argument("--technique", default="generic", choices=sorted(tq.TECHNIQUES))
    ap.add_argument("--nxdl", default="")
    ap.add_argument("--eln", default="")
    ap.add_argument("--config", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    convert_in_process(a.files, a.technique, a.nxdl, a.eln or None, a.out, a.config or None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
