# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""pynxtools reader ``assistant``: a :class:`~pynxtools.dataconverter.readers.multi.reader.MultiFormatReader` for
any application definition and any data file that :mod:`data_assistant.loaders` can read.

    dataconverter --reader assistant --nxdl NXsensor_scan data.csv eln_data.yaml [config.json]

* the data files (``self.extensions``) give the signals and axes: one NXdata group each (``data``, ``data_2`` ...);
* the ELN file (``*.yaml``) of the Data Assistant gives the metadata: its block ``data_assistant/nexus`` holds the
  values by template path, which the config dict maps with ``@eln``; other ELN files are flattened as usual
  (:func:`pynxtools.dataconverter.readers.utils.parse_yml`) and their keys go to the template paths of the same
  name;
* a config file (``*.json``) of the user is applied on top (``@attrs:<signal>/meta/<key>``, ``@data:<signal>``,
  ``@eln``).

The config dict is built in :meth:`AssistantReader.post_process` from what was read, so the reader works without
a config file.  :func:`with_nexus_values` puts the values of the form into the result of any other reader
(the plugins of the techniques), for template paths the reader left empty.
"""
from __future__ import annotations

import json
import os
from typing import Any

import yaml

from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader

from . import loaders, nexus

DATA_EXT = sorted(set(loaders.TABLE_EXT + loaders.IMAGE_EXT + loaders.HDF5_EXT +
                      (".npy", ".ibw", ".pos", ".epos", ".dm3", ".dm4", ".emd", ".ser", ".mrc", ".msa", ".spx", ".bcf", ".rpl")))


def _read_eln(path):
    with open(path, encoding="utf-8") as f:
        d = (json.load(f) if path.lower().endswith(".json") else yaml.safe_load(f)) or {}
    return d if isinstance(d, dict) else {}


class AssistantReader(MultiFormatReader):
    """Generic MultiFormatReader of the Data Assistant (see the module)."""

    supported_nxdls = ["*"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.extensions = {ext: self.handle_data_file for ext in DATA_EXT}
        self.extensions.update({".yaml": self.handle_eln, ".yml": self.handle_eln, ".json": self.handle_json})
        self.processing_order = [".yaml", ".yml", ".json"]
        self.signals: list[dict] = []
        self.nexus: dict[str, Any] = {}
        self.nxdl = ""
        self.user_config: str | None = None
        self.files: list[str] = []

    # ------------------------------------------------------------------ files
    def handle_eln(self, path):
        d = _read_eln(path)
        da = d.pop("data_assistant", None) or {}
        self.nexus.update(da.get("nexus") or {})
        self.nxdl = self.nxdl or da.get("nxdl") or ""
        from pynxtools.dataconverter.readers.utils import FlattenSettings, flatten_and_replace
        flat = flatten_and_replace(FlattenSettings(dic=d, convert_dict={"unit": "@units"}, replace_nested={},
                                                   parent_key="/ENTRY[entry]"))
        self.eln_data.update(flat)
        return {}

    def handle_json(self, path):
        d = _read_eln(path)
        if any(str(k).startswith("/ENTRY") for k in d):
            self.user_config = path
            return {}
        return self.handle_eln(path)

    def handle_data_file(self, path):
        sigs = loaders.read_any(path)
        base = loaders.nx_name(os.path.splitext(os.path.basename(path))[0])
        for s in sigs:
            s["file"] = os.path.basename(path)
            s["base"] = base
        self.signals += sigs
        self.files.append(path)
        return {}

    # ------------------------------------------------------------------ callbacks
    def _sig(self, path):
        name, _, rest = path.partition("/")
        s = next((x for x in self.signals if x["key"] == name), None)
        return s, rest

    def get_data(self, key, path):
        s, rest = self._sig(path)
        if s is None:
            return None
        if rest == "":
            return s["data"]
        if rest == "units":
            return s.get("units") or None
        if rest.startswith("axis"):
            i, _, what = rest[4:].partition("/")
            a = s["axes"][int(i)]
            return (a.get("units") or None) if what == "units" else a["data"]
        return None

    def get_attr(self, key, path):
        s, rest = self._sig(path)
        if s is None or not rest.startswith("meta/"):
            return None
        return s.get("meta", {}).get(rest[5:])

    def get_eln_data(self, key, path):
        k = path or key
        if k in self.nexus:
            return self.nexus[k]
        return self.eln_data.get(k)

    # ------------------------------------------------------------------ the config dict
    def _data_group(self, n):
        tp = nexus.find(self.nxdl, ["/entry/data"]) if self.nxdl else ""
        base = tp.replace("/ENTRY[entry]/", "/ENTRY/") if tp else "/ENTRY/DATA[data]"
        if n == 1:
            return base
        head, _, last = base.rpartition("/")
        concept = last.split("[")[0] if "[" in last else "DATA"
        return f"{head}/{concept}[data_{n}]"

    def post_process(self):
        cfg: dict[str, Any] = {}
        used = set()
        for i, s in enumerate(self.signals, 1):
            key = s["name"] if s["name"] not in used else f"{s['name']}_{i}"
            if len(self.files) > 1 and key in used:
                key = f"{s['base']}_{s['name']}"
            used.add(key)
            s["key"] = key
            g = self._data_group(i)
            cfg[f"{g}/@signal"] = key
            cfg[f"{g}/DATA[{key}]"] = f"@data:{key}"
            if s.get("units"):
                cfg[f"{g}/DATA[{key}]/@units"] = f"@data:{key}/units"
            if s.get("title"):
                cfg[f"{g}/title"] = str(s["title"])[:200]
            axes = []
            for j, a in enumerate(s.get("axes") or []):
                an = a["name"] if a["name"] != key else f"{a['name']}_axis"
                if an in axes:
                    an = f"{an}_{j}"
                axes.append(an)
                cfg[f"{g}/AXISNAME[{an}]"] = f"@data:{key}/axis{j}"
                if a.get("units"):
                    cfg[f"{g}/AXISNAME[{an}]/@units"] = f"@data:{key}/axis{j}/units"
                cfg[f"{g}/@AXISNAME_indices[{an}_indices]"] = j
            if axes:
                cfg[f"{g}/@axes"] = axes
        if self.signals:
            cfg["/ENTRY/@default"] = self._data_group(1).rsplit("/", 1)[-1].split("[")[-1].rstrip("]")
        tpl = nexus.template(self.nxdl) if self.nxdl else {}
        for k in self.eln_data:                    # plain ELN keys: where the definition has them
            if k.startswith("/ENTRY[entry]/") and (not tpl or k in tpl or k.split("/@")[0] in tpl):
                cfg[k.replace("/ENTRY[entry]/", "/ENTRY/", 1)] = f"@eln:{k}"
        for k in self.nexus:                       # the form of the Data Assistant
            cfg[k.replace("/ENTRY[entry]/", "/ENTRY/", 1)] = f"@eln:{k}"
        prog = nexus.find(self.nxdl, ["/entry/process/program"]) if self.nxdl else ""
        if prog:
            from . import __version__
            cfg[prog.replace("/ENTRY[entry]/", "/ENTRY/", 1)] = "Data Assistant"
            cfg[prog.replace("/ENTRY[entry]/", "/ENTRY/", 1) + "/@version"] = __version__
            cfg[prog.replace("/ENTRY[entry]/", "/ENTRY/", 1) + "/@program_url"] = \
                "https://github.com/christophys/NOMAD_DataAssistant"
        if self.user_config:
            with open(self.user_config, encoding="utf-8") as f:
                cfg.update(json.load(f))
        self.config_dict = cfg
        return {}

    def read(self, template=None, file_paths=None, objects=None, **kwargs):
        self.nxdl = kwargs.get("nxdl") or os.environ.get("DATA_ASSISTANT_NXDL", "")
        return super().read(template=template, file_paths=file_paths, objects=objects, **kwargs)


READER = AssistantReader


def with_nexus_values(reader_cls):
    """``reader_cls`` with the values of ``data_assistant/nexus`` of the ELN file written into the template paths
    that it left empty (and the block removed from the ELN file the reader gets)."""
    import tempfile

    class Wrapped(reader_cls):
        def read(self, template=None, file_paths=None, objects=None, **kwargs):
            values, paths, tmp = {}, [], None
            for p in file_paths or ():
                if p.lower().endswith((".yaml", ".yml")):
                    try:
                        d = _read_eln(p)
                    except Exception:  # noqa: BLE001
                        d = {}
                    if "data_assistant" in d:
                        values.update((d.pop("data_assistant") or {}).get("nexus") or {})
                        tmp = tmp or tempfile.mkdtemp(prefix="da_eln_")
                        q = os.path.join(tmp, os.path.basename(p))
                        with open(q, "w", encoding="utf-8") as f:
                            yaml.safe_dump(d, f, sort_keys=False, allow_unicode=True)
                        p = q
                paths.append(p)
            try:
                out = super().read(template=template, file_paths=tuple(paths), objects=objects, **kwargs)
            finally:
                if tmp:
                    import shutil
                    shutil.rmtree(tmp, ignore_errors=True)
            if out is None:
                return out
            names = sorted({k.split("]", 1)[0][len("/ENTRY["):] for k in out
                            if k.startswith("/ENTRY[") and out[k] is not None})
            if names and "entry" not in names:          # the reader named its entries itself (e.g. xps)
                values = {k.replace("/ENTRY[entry]/", f"/ENTRY[{n}]/", 1): v for n in names
                          for k, v in values.items()}
            n = 0
            for k, v in values.items():
                try:
                    cur = out[k] if k in out else None
                except Exception:  # noqa: BLE001
                    cur = None
                if cur is None or (isinstance(cur, str) and not cur.strip()):
                    out[k] = v
                    n += 1
            print(f"data assistant: {n} value(s) of the form written by the converter")
            return out

    Wrapped.__name__ = f"DataAssistant{reader_cls.__name__}"
    Wrapped.supported_nxdls = getattr(reader_cls, "supported_nxdls", ["*"])
    return Wrapped
