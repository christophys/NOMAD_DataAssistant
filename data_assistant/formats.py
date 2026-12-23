# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Inspection of data files of any technique (tab 1 of the app): format, the techniques that can read the file,
kind and shape of the data, a note -- the functions of :mod:`emingest.formats` (which inspects EM files)."""
from __future__ import annotations

import os

from emingest import formats as emf

from . import techniques as tq

KINDS = ["spectrum", "image", "spectrum image / map", "data cube", "series", "table", "scan", "point cloud",
         "diffraction pattern", "other"] + [k for k in emf.KINDS if k not in ("spectrum", "image", "other")]
FORMAT_NAMES = {".vms": "VAMAS", ".npl": "VAMAS", ".sle": "SpecsLab (SLE)", ".xy": "SpecsLab Prodigy (XY)",
                ".ibw": "Igor binary wave", ".pxp": "Igor packed experiment", ".spe": "PHI MultiPak",
                ".pro": "PHI MultiPak profile", ".rod": "Raman Open Database", ".xrdml": "Panalytical XRDML",
                ".brml": "Bruker BRML", ".rasx": "Rigaku RASX", ".sxm": "Nanonis SXM", ".sm4": "Omicron SM4",
                ".spm": "Bruker SPM", ".flt": "Bruker FLT", ".jpk": "JPK", ".pos": "APT POS", ".epos": "APT ePOS",
                ".apt": "APSuite APT", ".rrng": "RRNG ranging", ".rng": "RNG ranging", ".h5": "HDF5",
                ".hdf5": "HDF5", ".csv": "CSV table", ".tsv": "TSV table", ".txt": "text", ".dat": "data (text)"}


def _kind(shape):
    n = len([s for s in shape if s > 1])
    return {0: "other", 1: "spectrum", 2: "image", 3: "data cube"}.get(n, "data cube")


def inspect_file(path, max_mb=200, technique=""):
    """dict(name, path, size, format, readers, kind, shape, note, metadata, techniques=[(id, score, why)])."""
    name = os.path.basename(path)
    n = name.lower()
    ext = os.path.splitext(n)[1]
    if n.endswith(emf.SKIP_NAMES) or n.endswith(".eln"):
        return emf.inspect_file(path)
    if n.endswith(emf.NEXUS_SUFFIXES):
        info = emf.inspect_file(path)
        info["techniques"] = [("nexus", 10, info.get("note", ""))]
        return info
    det = tq.detect(path)
    best = det[0][0] if det else ""
    if technique == "em" or (best == "em" and not technique):
        info = emf.inspect_file(path)
        info["techniques"] = det
        return info
    info = {"name": name, "path": path, "size": os.path.getsize(path) if os.path.isfile(path) else 0,
            "format": FORMAT_NAMES.get(ext, ext.lstrip(".").upper() or "?"), "readers": [], "kind": "other",
            "kinds": [], "shape": [], "axes": [], "title": "", "signal_type": "", "note": "", "metadata": {},
            "techniques": det}
    if n.endswith(".json") or n.endswith(".oasis.specific.yaml"):
        info.update(format="config", note="config file of the reader (used for the conversion)")
        return info
    names = [tq.TECHNIQUES[t].label.split(" (")[0] for t, _s, _w in det if t in tq.TECHNIQUES]
    info["readers"] = [tq.TECHNIQUES[t].reader for t, _s, _w in det if t in tq.TECHNIQUES]
    if names:
        info["note"] = "readable as: " + ", ".join(names[:3]) + (f" ({det[0][2]})" if det[0][2] else "")
    else:
        info["note"] = "format not known to the pynxtools readers: uploaded as it is (or read as a table / image)"
    if info["size"] <= max_mb * 1e6 and ext in (".csv", ".tsv", ".txt", ".dat", ".xy", ".tif", ".tiff", ".png",
                                                ".jpg", ".jpeg", ".npy", ".ibw", ".h5", ".hdf5", ".pos", ".epos"):
        try:
            from . import loaders
            sigs = loaders.read_any(path)
            s = max(sigs, key=lambda x: getattr(x["data"], "size", 0))
            info["shape"] = list(getattr(s["data"], "shape", []))
            info["kind"] = "table" if len(sigs) > 2 and len(info["shape"]) == 1 else _kind(info["shape"])
            if ext in (".pos", ".epos"):
                info["kind"] = "point cloud"
            info["kinds"] = [info["kind"]]
        except Exception as e:  # noqa: BLE001
            if not names:
                info["note"] += f"; not readable: {str(e)[:100]}"
    elif best in ("xps", "xas", "raman", "ellips", "xrd"):
        info["kind"] = "spectrum"
    elif best == "spm":
        info["kind"] = "spectrum" if ext == ".dat" else "image"
    elif best == "apm":
        info["kind"] = "point cloud" if ext not in (".rrng", ".rng", ".env") else "other"
    elif best == "mpes":
        info["kind"] = "data cube"
    return info


def supported_extensions():
    ext = set(emf.supported_extensions())
    for t in tq.TECHNIQUES.values():
        ext.update(e for e in t.extensions if e.startswith("."))
    return sorted(ext)


def is_sidecar(path):
    n = path.lower()
    return n.endswith((".oasis.specific.yaml",)) or (n.endswith(".json") and not n.endswith(".archive.json"))


class Formats:
    """:mod:`emingest.formats` with the inspection of all techniques (and the selected one first)."""
    KINDS = KINDS

    def __init__(self, technique=""):
        self.technique = technique

    def inspect_file(self, path, max_eager_mb=200):
        return inspect_file(path, max_eager_mb, technique=self.technique)

    def supported_extensions(self):
        return supported_extensions()

    def is_sidecar(self, path):
        if self.technique == "em":
            return emf.is_sidecar(path)
        return is_sidecar(path)

    def __getattr__(self, name):
        return getattr(emf, name)
