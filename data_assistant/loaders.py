# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Generic readers of data files for the MultiFormatReader of the Data Assistant: text tables (csv, tsv, xy, dat,
txt), images (tif, png, jpg), HDF5, NumPy, Igor waves and -- through rosettasciio -- the many formats of
electron microscopy and spectroscopy it knows.

Every reader returns a list of signals: dict(name, data, units, axes=[dict(name, data, units)], title, meta)."""
from __future__ import annotations

import os
import re

import numpy as np

TABLE_EXT = (".csv", ".tsv", ".txt", ".dat", ".xy", ".asc", ".prn")
IMAGE_EXT = (".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp")
HDF5_EXT = (".h5", ".hdf5", ".hdf", ".he5")
MAX_ELEMENTS = 2_000_000_000


def nx_name(s, default="data"):
    """A valid NeXus name: letters, digits and _ (not starting with a digit)."""
    s = re.sub(r"[^0-9A-Za-z_]+", "_", str(s or "")).strip("_").lower()
    if not s:
        s = default
    if s[0].isdigit():
        s = "n" + s
    return s[:60]


_UNIT = re.compile(r"^\s*(.*?)\s*[\(\[]\s*([^\)\]]*)\s*[\)\]]\s*$")


def _name_unit(h):
    m = _UNIT.match(h or "")
    if m:
        return m.group(1) or h, m.group(2)
    return h, ""


def _num(p):
    p = p.strip().strip('"')
    if not p:
        return None
    try:
        return float(p.replace(",", ".") if p.count(",") == 1 and "." not in p else p)
    except ValueError:
        return None


def read_table(path, max_lines=5_000_000):
    """Columns of a text table (text columns are left out): the first numeric column is the axis, the others
    are signals of the same NXdata group.  ``key: value`` / ``key = value`` lines of the header go to meta."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()[:max_lines]
    best = (0, None, ())                         # (rows, sep, numeric column indices)
    for sep in ("\t", ";", ",", None):
        pattern = {}
        for ln in lines[:20000]:
            if not ln.strip() or ln.lstrip().startswith(("#", "%", "//")):
                continue
            parts = ln.split(sep) if sep else ln.split()
            idx = tuple(i for i, x in enumerate(parts) if _num(x) is not None)
            if idx and len(idx) >= max(1, len(parts) - 2):
                pattern[(len(parts), idx)] = pattern.get((len(parts), idx), 0) + 1
        if pattern:
            (n, idx), rows = max(pattern.items(), key=lambda kv: (kv[1], len(kv[0][1])))
            if rows > best[0] and (len(idx) > 1 or best[0] == 0):
                best = (rows, sep, (n, idx))
    rows, sep, shape = best
    if rows < 2:
        raise ValueError("no numeric table found")
    ntok, idx = shape
    data, header, meta = [], None, {}
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        parts = ln.split(sep) if sep else ln.split()
        if len(parts) == ntok and all(_num(parts[i]) is not None for i in idx) and \
                not ln.lstrip().startswith(("#", "%", "//")):
            data.append([_num(parts[i]) for i in idx])
            continue
        if data:
            continue                           # trailing text
        t = s.lstrip("#%/ ").strip()
        m = re.match(r"^([^:=]{1,60})[:=]\s*(.+)$", t)
        if m and len(meta) < 200:
            meta[m.group(1).strip()] = m.group(2).strip()
        hp = [p.strip().strip('"') for p in (t.split(sep) if sep else t.split())]
        if len(hp) == ntok:
            header = [hp[i] for i in idx]
        elif len(hp) == len(idx):
            header = hp
    arr = np.asarray(data, dtype=float)
    ncol = arr.shape[1]
    names = header or (["x"] + [f"y{i}" for i in range(1, ncol)] if ncol > 1 else ["y"])
    nu = [_name_unit(h) for h in names]
    if ncol == 1:
        return [dict(name=nx_name(nu[0][0], "data"), data=arr[:, 0], units=nu[0][1], axes=[], title="",
                     meta=meta)]
    ax = dict(name=nx_name(nu[0][0], "x"), data=arr[:, 0], units=nu[0][1])
    sigs = []
    for i in range(1, ncol):
        sigs.append(dict(name=nx_name(nu[i][0], f"y{i}"), data=arr[:, i], units=nu[i][1], axes=[ax],
                         title="", meta=meta if i == 1 else {}))
    return sigs


def read_image(path):
    ext = os.path.splitext(path)[1].lower()
    arr = None
    if ext in (".tif", ".tiff"):
        try:
            import tifffile
            arr = tifffile.imread(path)
        except Exception:  # noqa: BLE001
            arr = None
    if arr is None:
        from PIL import Image
        with Image.open(path) as im:
            arr = np.asarray(im)
    arr = np.asarray(arr)
    if arr.ndim == 3 and arr.shape[-1] in (3, 4):
        arr = arr[..., :3].mean(axis=-1)
    axes = []
    names = ["y", "x"] if arr.ndim == 2 else [f"axis{i}" for i in range(arr.ndim)]
    for i, n in enumerate(names):
        axes.append(dict(name=n, data=np.arange(arr.shape[i], dtype=float), units="pixel"))
    return [dict(name="image", data=arr, units="", axes=axes, title=os.path.basename(path), meta={})]


def read_hdf5(path, max_signals=4):
    import h5py
    found = []
    with h5py.File(path, "r") as f:
        def visit(name, obj):
            if isinstance(obj, h5py.Dataset) and obj.dtype.kind in "iufc" and obj.ndim >= 1 and obj.size > 1:
                found.append((obj.size, name))
        f.visititems(visit)
        found.sort(reverse=True)
        out = []
        for _size, name in found[:max_signals]:
            d = f[name]
            if d.size > MAX_ELEMENTS:
                continue
            arr = d[()]
            u = d.attrs.get("units", d.attrs.get("unit", ""))
            u = u.decode() if hasattr(u, "decode") else str(u)
            axes = []
            for i in range(arr.ndim):
                scale = None
                try:
                    if d.dims[i] and len(d.dims[i]):
                        scale = d.dims[i][0]
                except Exception:  # noqa: BLE001
                    scale = None
                if scale is not None and scale.shape == (arr.shape[i],):
                    su = scale.attrs.get("units", "")
                    axes.append(dict(name=nx_name(scale.name.split("/")[-1], f"axis{i}"), data=scale[()],
                                     units=su.decode() if hasattr(su, "decode") else str(su)))
                else:
                    axes.append(dict(name=f"axis{i}", data=np.arange(arr.shape[i], dtype=float), units=""))
            out.append(dict(name=nx_name(name.split("/")[-1]), data=arr, units=u, axes=axes, title=name, meta={}))
    if not out:
        raise ValueError("no numeric data sets in the HDF5 file")
    return out


def read_npy(path):
    arr = np.load(path, allow_pickle=False)
    axes = [dict(name=f"axis{i}", data=np.arange(n, dtype=float), units="") for i, n in enumerate(arr.shape)]
    return [dict(name="data", data=arr, units="", axes=axes, title=os.path.basename(path), meta={})]


def read_ibw(path):
    from igor2 import binarywave
    w = binarywave.load(path)["wave"]
    arr = np.asarray(w["wData"])
    h = w["wave_header"]
    axes = []
    sfa, sfb = h.get("sfA", [1] * 4), h.get("sfB", [0] * 4)
    dunits = [u.decode(errors="replace") if hasattr(u, "decode") else str(u) for u in h.get("dimUnits", [])] \
        if "dimUnits" in h else []
    for i, n in enumerate(arr.shape):
        u = ""
        if i < len(dunits):
            u = "".join(c for c in dunits[i] if c.isprintable()).strip()
        axes.append(dict(name=f"axis{i}", data=sfb[i] + sfa[i] * np.arange(n, dtype=float), units=u))
    note = w.get("note", b"")
    note = note.decode(errors="replace") if hasattr(note, "decode") else str(note)
    meta = {}
    for ln in note.replace("\r", "\n").split("\n"):
        if "=" in ln and len(meta) < 200:
            k, v = ln.split("=", 1)
            meta[k.strip()] = v.strip()
    name = h.get("bname", b"wave")
    name = name.decode(errors="replace") if hasattr(name, "decode") else str(name)
    return [dict(name=nx_name(name, "wave"), data=arr, units="", axes=axes, title=name, meta=meta)]


def read_pos(path):
    """Atom probe reconstruction (.pos: x, y, z, m/q; .epos: + 7 more columns), big-endian float32."""
    n = 11 if path.lower().endswith(".epos") else 4
    raw = np.fromfile(path, dtype=">f4")
    if n == 11:
        raw = np.fromfile(path, dtype=np.dtype([("f", ">f4", (9,)), ("i", ">u4", (2,))]))
        xyzm = raw["f"][:, :4]
    else:
        xyzm = raw[: raw.size // 4 * 4].reshape(-1, 4)
    ion = dict(name="ion", data=np.arange(xyzm.shape[0], dtype=float), units="")
    return [dict(name="mass_to_charge", data=xyzm[:, 3].astype(float), units="Da", axes=[ion],
                 title="mass-to-charge-state ratio", meta={}),
            dict(name="position_z", data=xyzm[:, 2].astype(float), units="nm", axes=[ion], title="", meta={})]


def read_rsciio(path):
    from emingest import formats as emf
    _fmt, sigs = emf.read_signals(path, lazy=False)
    out = []
    for s in sigs:
        arr = np.asarray(s["data"])
        axes = []
        for i, a in enumerate(s.get("axes") or []):
            n = int(a.get("size", arr.shape[i] if i < arr.ndim else 1))
            axes.append(dict(name=nx_name(a.get("name"), f"axis{i}"),
                             data=float(a.get("offset", 0)) + float(a.get("scale", 1)) * np.arange(n),
                             units=str(a.get("units") or "")))
        out.append(dict(name="data", data=arr, units="", axes=axes,
                        title=str(((s.get("metadata") or {}).get("General") or {}).get("title") or ""), meta={}))
    return out


def read_any(path):
    """The signals of a data file (the first reader that works)."""
    ext = os.path.splitext(path)[1].lower()
    tries = []
    if ext in IMAGE_EXT:
        tries.append(read_image)
    if ext in HDF5_EXT:
        tries.append(read_hdf5)
    if ext == ".npy":
        tries.append(read_npy)
    if ext == ".ibw":
        tries.append(read_ibw)
    if ext in (".pos", ".epos"):
        tries.append(read_pos)
    if ext in TABLE_EXT:
        tries.append(read_table)
    tries.append(read_rsciio)
    if read_table not in tries:
        tries.append(read_table)
    err = None
    for fn in tries:
        try:
            sigs = fn(path)
            if sigs:
                return sigs
        except Exception as e:  # noqa: BLE001
            err = e
    raise ValueError(f"cannot read {os.path.basename(path)}: {err}")
