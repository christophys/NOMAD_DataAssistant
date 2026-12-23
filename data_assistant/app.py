# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The Data Assistant: the app of EMingest for data of every technique of pynxtools and its plugins, with ELN
functions.

What it adds to EMingest (:class:`emingest.app.App`, whose tabs, data sources, results block, elabFTW import,
chatbot, transfer and conversion it keeps):

* **Technique** (tab 1): detected from the files (or chosen) -- electron microscopy (EMingest itself),
  XPS, MPES/ARPES, XAS, Raman, ellipsometry, XRD, SPM (STM/AFM/STS), atom probe, Igor Pro data or any other
  data -- and the NeXus application definition.  The form of tab 2, the ELN file of the reader, the conversion
  (tab 4 and the NOMAD action) and the ELN entries follow it.
* **Tab 2** gets the fields of the technique (from the ELN template of its pynxtools plugin and the required
  fields of the definition) and the ELN functions: the status of the entry, links to NOMAD entries (sample,
  parent sample, instrument, earlier measurements, analyses, protocols, publications) found by a search,
  filling the form from a linked sample or instrument (with its settings), and the protocol (steps with times,
  comments and attached files).
* **ELN entries without data** (an entry for a planned measurement or a sample): uploaded like a data set; data
  are added later (tab 6: *Add data to this entry*), with the same name and folder.
* **Tab 6 · Overview**: the ELN entries of the project (technique, status, tags, date), filtered by status or tag.
* The sample, the instrument and the measurement are NOMAD base sections (``CompositeSystem``, ``Instrument``,
  ``Measurement``; :mod:`data_assistant_nomad.schema_packages.assistant`), linked by a workflow
  (sample -> measurement -> NeXus files -> analyses).
"""
from __future__ import annotations

import html
import os
import re
import threading
import time

import ipywidgets as W
import yaml

from emingest import eln as emeln
from emingest import metadata as emd
from emingest import naming as emnaming
from emingest.app import MARK, App, _L, _ok, safe_name

from . import __version__, entries
from . import eln as deln
from . import formats as dfmt
from . import ingest as ding
from . import profile as dprof
from . import techniques as tq
from .agent import AssistantContext, DataAssistantBot
from .convert import Converter

MANUAL_URL = "https://github.com/christophys/NOMAD_DataAssistant#readme"
DEF_TO_TECH = {"NXem": "em", "NXxps": "xps", "NXmpes": "mpes", "NXmpes_arpes": "mpes", "NXraman": "raman",
               "NXellipsometry": "ellips", "NXxrd_pan": "xrd", "NXstm": "spm", "NXafm": "spm", "NXsts": "spm",
               "NXspm": "spm", "NXapm": "apm", **{n: "xas" for n in tq.XAS_NXDLS}}


def _all_definitions():
    try:
        import pynxtools
        base = os.path.join(os.path.dirname(pynxtools.__file__), "definitions")
        out = []
        for sub in ("applications", "contributed_definitions"):
            d = os.path.join(base, sub)
            out += [f[:-9] for f in os.listdir(d) if f.endswith(".nxdl.xml")] if os.path.isdir(d) else []
        return tuple(sorted(set(out)))
    except Exception:  # noqa: BLE001
        return tuple(DEF_TO_TECH)


class Naming:
    """:mod:`emingest.naming` with the top folder of the technique."""

    def __init__(self, technique):
        self.TOP_FOLDER = "EM" if technique == "em" else technique.upper()

    def __getattr__(self, name):
        return getattr(emnaming, name)


def _retext(w, done=None):
    """'NXem' -> 'NeXus' in the texts of a widget tree (the generic wording of the Data Assistant)."""
    done = done if done is not None else set()
    if id(w) in done:
        return
    done.add(id(w))
    rep = lambda s: (s.replace("NXem conversion", "NeXus conversion").replace("NXem files", "NeXus files")  # noqa
                     .replace("NXem file", "NeXus file").replace("to NXem", "to NeXus")
                     .replace("emingest schema", "Data Assistant schema").replace("NXem", "NeXus")
                     if isinstance(s, str) else s)
    if isinstance(w, (W.HTML, W.Label)) and isinstance(w.value, str):
        w.value = rep(w.value)
    if hasattr(w, "description") and isinstance(getattr(w, "description", None), str):
        try:
            w.description = rep(w.description)
        except Exception:  # noqa: BLE001
            pass
    if hasattr(w, "tooltip") and isinstance(getattr(w, "tooltip", None), str):
        try:
            w.tooltip = rep(w.tooltip)
        except Exception:  # noqa: BLE001
            pass
    if isinstance(w, (W.RadioButtons, W.Dropdown)) and w.options and isinstance(w.options[0], tuple):
        v = w.value
        w.options = [(rep(a), b) for a, b in w.options]
        w.value = v
    for c in getattr(w, "children", ()) or ():
        _retext(c, done)


class DataAssistantApp(App):
    ASSISTANT = DataAssistantBot
    ALLOW_NO_FILES = True
    ACTION_ID = ding.ACTION_ID
    NEXUS_DEFINITIONS = _all_definitions()
    SIDE_FILES = App.SIDE_FILES + (".provenance.archive.yaml",)

    def __init__(self, *args, technique="", nxdl="", **kw):
        self._choice = technique or "auto"
        self._links, self._steps, self._overview = [], [], []
        self._set_modules(technique if technique and technique != "auto" else "generic", nxdl)
        super().__init__(*args, **kw)

    # ------------------------------------------------------------------ the modules of the technique
    def _set_modules(self, technique, nxdl=""):
        t = tq.get(technique)
        self.technique = technique
        self.nxdl = nxdl if nxdl in t.nxdls or technique == "generic" and nxdl else t.default_nxdl
        self.md = dprof.profile(technique, self.nxdl)
        self.cv = Converter(technique, self.nxdl)
        self.formats = dfmt.Formats(technique)
        self._ingest = ding.Ingest(technique, self.nxdl)
        self._naming = Naming(technique)
        self.elnm = emeln if technique == "em" else deln.ElnModule(self.md)
        if technique == "em":                  # EMingest itself (its form, ELN schema and conversion)
            self._ingest.build_dataset = self._em_build

    def _em_build(self, *a, **kw):
        from emingest import ingest as eming
        return eming.build_dataset(*a, **kw)

    @property
    def ingest(self):
        return self._ingest

    @property
    def naming(self):
        return self._naming

    def set_technique(self, technique, nxdl="", keep=True):
        """Switch the technique (and definition): the form of tab 2 is rebuilt, its values kept."""
        if technique == self.technique and (not nxdl or nxdl == self.nxdl):
            return
        meta = self.get_meta() if keep and hasattr(self, "mw") else None
        prev = self._ingest.previous if hasattr(self, "_ingest") else None
        self._set_modules(technique, nxdl)
        self._ingest.previous = prev
        if hasattr(self, "tabs"):
            ch = list(self.tabs.children)
            ch[1] = self._meta_tab()
            _retext(ch[1])
            self.tabs.children = ch
            self._sync_tech_widgets()
            self._render_table()
        if meta is not None:
            base = self.md.empty()
            self.set_meta(self.md.merge(base, meta, overwrite=True) if hasattr(self.md, "merge") else meta)
        self.log(f"technique: {tq.get(technique).label}, definition {self.nxdl}")

    # ------------------------------------------------------------------ UI
    def _build(self, nomad_url, token):
        super()._build(nomad_url, token)
        import emingest
        hdr = W.HTML(f"<h3 style='margin:4px 0'>Data Assistant <small style='color:#777'>{__version__} "
                     f"(EMingest {emingest.__version__})</small> <small style='font-weight:normal;font-size:13px'>"
                     f"<a href='{MANUAL_URL}' target='_blank' rel='noopener'>&#128214; User guide</a></small>"
                     f"</h3><small>Data of any technique of pynxtools into NOMAD, with their metadata and ELN entries: "
                     f"add files (tab 1) — or none, for an ELN entry only —, describe them and link related entries "
                     f"(tab 2), upload (tab 4); the chatbot (tab 5) helps, the overview (tab 6) lists the entries of "
                     f"the project.</small>")
        self.w_tech = W.Dropdown(options=[("detect from the files", "auto")] + tq.choices(), value=self._choice,
                                 layout=_L(width="420px"))
        self.w_nxdl = W.Dropdown(options=[], layout=_L(width="200px"))
        self.w_tech_note = W.HTML()
        self.w_tech.observe(lambda ch: self._tech_chosen(), names="value")
        self.w_nxdl.observe(lambda ch: self._nxdl_chosen(), names="value")
        tech_row = W.VBox([W.HBox([W.HTML("<b>Technique</b>", layout=_L(width="90px")), self.w_tech,
                                   W.HTML("&nbsp;definition&nbsp;"), self.w_nxdl]), self.w_tech_note],
                          layout=_L(border="1px solid #e0e0e0", padding="4px", margin="0 0 6px 0"))
        tab1 = self.tabs.children[0]
        tab1.children = (tech_row,) + tuple(tab1.children)
        self.tabs.children = list(self.tabs.children) + [self._overview_tab()]
        for i, t in enumerate(["1 · Files", "2 · Metadata & ELN", "3 · elabFTW import", "4 · To NOMAD",
                               "5 · Chatbot", "6 · Overview"]):
            self.tabs.set_title(i, t)
        self.ui.children = (hdr,) + tuple(self.ui.children[1:])
        fmts = "".join(f"<li><b>{html.escape(t.label)}</b>: {html.escape(t.note)}</li>"
                       for t in tq.TECHNIQUES.values())
        for w in tab1.children:
            if isinstance(w, W.HTML) and "formats read by rosettasciio" in w.value:
                w.value = ("<small>Any number of files, of any size (transferred in chunks). Other files (notes, "
                           "PDFs …) are uploaded as they are. No files: the data set is an ELN entry only.</small>"
                           "<details style='font-size:12px;color:#666'><summary>techniques and formats</summary>"
                           f"<ul style='margin:2px 0'>{fmts}</ul></details>")
        _retext(self.ui)
        self._sync_tech_widgets()

    def _target_block(self):
        from emingest.target import ResultTarget
        self.target = ResultTarget(
            self.source, store=self.store, app="data_assistant", what="data set and its conversion",
            work_dir=self.work_dir, naming_default=os.environ.get("DATA_ASSISTANT_NAMING", "off") == "on",
            show_codes=("proj", "nameabr", "exp", "sample", "version"),
            folder_hint="folder in the project (default: <technique>/<title>)",
            base_hint="base name of the ELN files (default: from the title)", on_change=self._refresh_check,
            preview=False)

    def _sync_tech_widgets(self):
        t = tq.get(self.technique)
        opts = list(t.nxdls) if self.technique != "generic" else list(t.nxdls) + [
            d for d in self.NEXUS_DEFINITIONS if d not in t.nxdls]
        self._syncing = True
        try:
            self.w_nxdl.options = opts
            self.w_nxdl.value = self.nxdl if self.nxdl in opts else opts[0]
        finally:
            self._syncing = False
        mfr = "MultiFormatReader" if t.mfr else "reader"
        auto = " (detected from the files)" if self.w_tech.value == "auto" else ""
        self.w_tech_note.value = (f"<small><b>{html.escape(t.label)}</b>{auto}: pynxtools {mfr} "
                                  f"<code>{html.escape(t.reader)}</code> ({html.escape(t.plugin)}) — "
                                  f"{html.escape(t.note)}. If it cannot read a file, the MultiFormatReader of the Data "
                                  f"Assistant writes its data and the metadata of tab 2. No files: an ELN entry only "
                                  f"(data can be added later, tab 6).</small>")

    def _tech_chosen(self):
        v = self.w_tech.value
        self._choice = v
        if v == "auto":
            self._auto_technique(force=True)
        else:
            self.set_technique(v)
        self._sync_tech_widgets()

    def _nxdl_chosen(self):
        if getattr(self, "_syncing", False) or not self.w_nxdl.value or self.w_nxdl.value == self.nxdl:
            return
        self.set_technique(self.technique, self.w_nxdl.value)

    def _auto_technique(self, force=False):
        with self.lock:
            fl = [f for f in self.files.values() if f.get("ready")]
        if not fl:
            return
        data = [f for f in fl if not f["name"].lower().endswith(self.SIDE_FILES + (".json",))]
        tot = {}
        nx_def = ""
        for f in data:
            for t, s, why in f.get("techniques") or []:
                if t == "nexus":
                    nx_def = nx_def or why.replace("NeXus", "").strip()
                    continue
                tot[t] = tot.get(t, 0) + s
        best = max(tot, key=tot.get) if tot else DEF_TO_TECH.get(nx_def, "")
        if not best:
            return
        nxdl = nx_def if nx_def in tq.get(best).nxdls else ""
        if best == "spm" and not nxdl:
            nxdl = tq.spm_nxdl_for(data[0]["path"])
        if best != self.technique or (nxdl and nxdl != self.nxdl) or force:
            self.set_technique(best, nxdl)

    def _after_inspect(self):
        if getattr(self, "_choice", "auto") == "auto":
            with self.lock:
                ready = all(f["ready"] for f in self.files.values())
            if ready:
                self._auto_technique()
        super()._after_inspect()

    # ------------------------------------------------------------------ tab 2: technique fields + ELN
    def _meta_tab(self):
        box = super()._meta_tab()
        blocks = [self._technique_block(), self._eln_block()]
        box.children = tuple(box.children) + tuple(b for b in blocks if b is not None)
        return box

    def _technique_block(self):
        if self.technique == "em" or not hasattr(self.md, "tfields"):
            return None
        groups = {}
        for f in self.md.tfields + self.md.nfields:
            sec = "technique" if f in self.md.tfields else "nexus"
            if f["type"] == "bool":
                w = W.Checkbox(value=False, indent=False, layout=_L(width="330px"))
            else:
                ex = f.get("example")
                ph = "" if ex in (None, "") else (", ".join(map(str, ex)) if isinstance(ex, list) else str(ex))
                w = W.Text(placeholder=("e.g. " + ph)[:80] if ph else "", layout=_L(width="330px"))
            self.mw[(sec, f["key"])] = w
            w.observe(lambda _ch: self._refresh_check(), names="value")
            unit = f" ({f['unit']})" if f.get("unit") else ""
            where = f["key"].replace("::", " / ") if sec == "technique" else f["key"]
            row = W.HBox([W.HTML(f"{MARK[f['level']]} {html.escape(f['label'])}{html.escape(unit)}",
                                 layout=_L(width="260px")), w,
                          W.HTML(f"<small style='color:#999'>{html.escape(where)}</small>", layout=_L(width="420px"))])
            groups.setdefault(f["group"], []).append(row)
        if not groups:
            return W.HTML(f"<small>{html.escape(tq.get(self.technique).label)}: no extra fields (the metadata come "
                          f"from the data files and the fields above).</small>")
        acc = W.Accordion(children=[W.VBox(rows) for rows in groups.values()])
        for i, g in enumerate(groups):
            n_req = sum(1 for r in groups[g] if "color:#c62828" in r.children[0].value)
            n = len(groups[g])
            acc.set_title(i, f"{g.replace('_', ' ')} ({n} field{'s' if n != 1 else ''}" +
                          (f", {n_req} required)" if n_req else ")"))
        acc.selected_index = None
        head = W.HTML(f"<b style='font-size:14px'>{html.escape(tq.get(self.technique).label)} — "
                      f"{html.escape(self.nxdl)}</b> <small>fields of the ELN template of "
                      f"{html.escape(tq.get(self.technique).plugin)} and the required fields of the definition "
                      f"(the reader takes many of them from the data files: fill in what the files do not have)"
                      f"</small>")
        return W.VBox([head, acc], layout=_L(margin="6px 0"))

    def _eln_block(self):
        lab = lambda t, w="150px": W.HTML(t, layout=_L(width=w))  # noqa: E731
        self.w_status = W.Dropdown(options=deln.STATUSES, value="measured", layout=_L(width="160px"))
        # links
        self.w_link_role = W.Dropdown(options=deln.LINK_ROLES, value="sample", layout=_L(width="140px"))
        self.w_link_q = W.Text(placeholder="name, file or lab ID (empty: the newest)", layout=_L(width="300px"))
        b_find = W.Button(description="Search NOMAD", icon="search", layout=_L(width="140px"))
        b_find.on_click(lambda _: threading.Thread(target=self.search_links, daemon=True).start())
        self.w_link_hits = W.SelectMultiple(options=[], rows=5, layout=_L(width="640px"))
        b_add = W.Button(description="link selected", icon="link", layout=_L(width="140px"))
        b_add.on_click(lambda _: self.add_selected_links())
        self.w_link_ref = W.Text(placeholder="or paste a NOMAD entry link / reference / DOI", layout=_L(width="420px"))
        b_ref = W.Button(description="add", icon="plus", layout=_L(width="80px"))
        b_ref.on_click(lambda _: self.add_link(self.w_link_ref.value, self.w_link_role.value))
        self.w_links = W.Select(options=[], rows=4, layout=_L(width="640px"))
        b_rm = W.Button(description="remove", icon="trash", layout=_L(width="100px"))
        b_rm.on_click(lambda _: self.remove_link(self.w_links.value))
        b_fill = W.Button(description="fill the form from it", icon="download", layout=_L(width="180px"),
                          tooltip="sample: name, ID, formula, preparation; instrument: vendor, model, ... and its "
                                  "saved settings (fields of the technique)")
        b_fill.on_click(lambda _: threading.Thread(target=self.fill_from_link, args=(self.w_links.value,),
                                                   daemon=True).start())
        self.w_link_msg = W.HTML()
        # protocol
        self.w_step_name = W.Text(placeholder="step, e.g. 'sample mounted', 'bake-out', 'calibration'",
                                  layout=_L(width="330px"))
        self.w_step_time = W.Text(placeholder="YYYY-MM-DD HH:MM (empty: now)", layout=_L(width="190px"))
        self.w_step_comment = W.Textarea(placeholder="what was done / observed", layout=_L(width="640px",
                                                                                          height="50px"))
        self.w_step_files = W.SelectMultiple(options=[], rows=3, layout=_L(width="420px"))
        b_step = W.Button(description="add step", icon="plus", layout=_L(width="110px"))
        b_step.on_click(lambda _: self.add_step(self.w_step_name.value, self.w_step_time.value,
                                                self.w_step_comment.value, list(self.w_step_files.value)))
        self.w_steps_list = W.Select(options=[], rows=4, layout=_L(width="640px"))
        b_step_rm = W.Button(description="remove", icon="trash", layout=_L(width="100px"))
        b_step_rm.on_click(lambda _: self.remove_step(self.w_steps_list.index))
        self._render_links()
        self._render_steps()
        return W.VBox([
            W.HTML("<b style='font-size:14px'>ELN</b> <small>(NOMAD base sections: the sample is a "
                   "<i>CompositeSystem</i>, the instrument an <i>Instrument</i>, the data set a <i>Measurement</i> "
                   "with its steps; links are <i>SectionReferences</i>; a workflow connects them)</small>"),
            W.HBox([lab("status"), self.w_status]),
            W.HTML("<b>Related NOMAD entries</b> <small>— a linked sample / instrument entry is used instead of a "
                   "new one; 'parent sample' (e.g. the wafer a lamella was cut from) and analyses appear in the "
                   "workflow</small>"),
            W.HBox([lab("find"), self.w_link_role, self.w_link_q, b_find]),
            W.HBox([lab(""), self.w_link_hits, b_add]),
            W.HBox([lab(""), self.w_link_ref, b_ref]),
            W.HBox([lab("linked"), self.w_links, W.VBox([b_rm, b_fill])]), W.HBox([lab(""), self.w_link_msg]),
            W.HTML("<b>Protocol</b> <small>— steps of the measurement with time, comment and attached files of "
                   "tab 1 (they are uploaded with the data set)</small>"),
            W.HBox([lab("step"), self.w_step_name, self.w_step_time]),
            W.HBox([lab(""), self.w_step_comment]),
            W.HBox([lab("attachments"), self.w_step_files, b_step]),
            W.HBox([lab("steps"), self.w_steps_list, b_step_rm]),
        ], layout=_L(margin="8px 0", border="1px solid #e0e0e0", padding="6px"))

    # links
    def _render_links(self):
        if hasattr(self, "w_links"):
            self.w_links.options = [(f"{x.get('role')}: {x.get('name') or x.get('reference')}", i)
                                    for i, x in enumerate(self._links)]

    def search_links(self, text=None, role=None):
        role = role or self.w_link_role.value
        text = self.w_link_q.value if text is None else text
        cl = self.out or self.client
        if not cl:
            self.w_link_msg.value = _ok("connect to NOMAD first (tab 1)", False)
            return []
        try:
            rows = entries.search(cl, text, role)
        except Exception as e:  # noqa: BLE001
            self.w_link_msg.value = _ok(f"search failed: {e}", False)
            return []
        self._hits = rows
        self.w_link_hits.options = [(entries.describe(r), i) for i, r in enumerate(rows)]
        self.w_link_msg.value = f"<small>{len(rows)} {html.escape(role)} entr{'y' if len(rows) == 1 else 'ies'}" \
                                f"</small>"
        return rows

    def add_selected_links(self):
        for i in self.w_link_hits.value:
            r = self._hits[i]
            self._add(dict(name=r["name"], reference=r["reference"], role=self.w_link_role.value,
                           entry_id=r["entry_id"], upload_id=r["upload_id"]))

    def add_link(self, text, role="other", name=""):
        s = str(text or "").strip()
        if not s:
            return None
        up, eid = entries.parse_reference(s)
        if eid and up:
            ref = entries.reference(up, eid)
        elif s.startswith(("../upload", "http", "doi:", "10.")):
            ref = s
        else:
            self.w_link_msg.value = _ok("not a NOMAD entry link, reference or DOI", False)
            return None
        x = dict(name=name or (s if not eid else ""), reference=ref, role=role or "other")
        if eid:
            x.update(entry_id=eid, upload_id=up)
            if not x["name"] and (self.out or self.client):
                try:
                    a = entries.archive(self.out or self.client, ref) or {}
                    x["name"] = ((a.get("data") or {}).get("name") or (a.get("metadata") or {}).get("entry_name")
                                 or eid)
                except Exception:  # noqa: BLE001
                    x["name"] = eid
        self.w_link_ref.value = ""
        return self._add(x)

    def _add(self, x):
        if any(y.get("reference") == x["reference"] and y.get("role") == x["role"] for y in self._links):
            return x
        self._links.append({k: v for k, v in x.items() if v})
        self._render_links()
        self.w_link_msg.value = f"<small>linked: {html.escape(x['role'])} {html.escape(x.get('name') or '')}</small>"
        if x["role"] in ("sample", "instrument") and (self.out or self.client):
            threading.Thread(target=self.fill_from_link, args=(len(self._links) - 1, False), daemon=True).start()
        return x

    def remove_link(self, i):
        if i is not None and 0 <= i < len(self._links):
            self._links.pop(i)
            self._render_links()

    def fill_from_link(self, i, overwrite=True):
        """Sample / instrument fields (and the saved settings of an instrument) from a linked entry."""
        if i is None or not 0 <= i < len(self._links):
            return 0
        x = self._links[i]
        cl = self.out or self.client
        a = entries.archive(cl, x["reference"]) if cl else None
        if not a:
            self.w_link_msg.value = _ok(f"cannot read {x.get('name')}", False)
            return 0
        cur = self.get_meta()
        new = {"sample": {}, "instrument": {}, "technique": {}}
        if x["role"] in ("sample", "parent sample"):
            if x["role"] == "sample":
                new["sample"] = entries.sample_meta(a)
        elif x["role"] == "instrument":
            ins, settings, tech = entries.instrument_meta(a)
            new["instrument"] = ins
            if tech in tq.TECHNIQUES and tech != self.technique and self._choice == "auto":
                self.set_technique(tech)
                cur = self.get_meta()
            new["technique"] = {k: v for k, v in settings.items() if ("technique", k) in self.mw}
        else:
            return 0
        n = sum(1 for sec in new for k, v in new[sec].items()
                if v not in (None, "") and (overwrite or not (cur.get(sec) or {}).get(k)))
        self.set_meta(self.md.merge(cur, new, overwrite=overwrite))
        self.w_link_msg.value = f"<small>{n} field(s) filled from {html.escape(x.get('name') or '')}</small>"
        return n

    # protocol
    def _render_steps(self):
        if hasattr(self, "w_steps_list"):
            self.w_steps_list.options = [f"{(s.get('start_time') or '')[:16]}  {s.get('name')}" +
                                         (f"  [{len(s.get('attachments') or [])} file(s)]" if s.get('attachments')
                                          else "") for s in self._steps]
            with self.lock:
                names = sorted(self.files)
            self.w_step_files.options = names

    def add_step(self, name, when="", comment="", attachments=()):
        if not (str(name or "").strip() or str(comment or "").strip()):
            return None
        st = {"name": str(name or "step").strip(), "start_time": emd.to_iso(when) or emd.now_iso(),
              "comment": str(comment or "").strip(), "attachments": list(attachments)}
        self._steps.append(st)
        self._steps.sort(key=lambda s: s.get("start_time") or "")
        self.w_step_name.value = self.w_step_time.value = self.w_step_comment.value = ""
        self._render_steps()
        return st

    def remove_step(self, i):
        if i is not None and 0 <= i < len(self._steps):
            self._steps.pop(i)
            self._render_steps()

    def _render_table_now(self):
        super()._render_table_now()
        self.w_table.value = self.w_table.value.replace("can be converted to NXem",
                                                        f"can be converted to NeXus ({self.nxdl})")
        self._render_steps()

    # get / set
    def get_meta(self):
        m = super().get_meta()
        m["links"] = [dict(x) for x in self._links]
        files = {}
        with self.lock:
            for f in self.files.values():
                files[f["name"]] = f
        m["steps"] = [dict(s, attachments=[a for a in s.get("attachments") or [] if a in files or "/" in a])
                      for s in self._steps]
        if hasattr(self, "w_status"):
            m.setdefault("source", {})["status"] = self.w_status.value
        return m

    def set_meta(self, m):
        super().set_meta(m)
        if "links" in m:
            self._links = [dict(x) for x in m.get("links") or [] if isinstance(x, dict) and x.get("reference")]
            self._render_links()
        if m.get("steps"):
            self._steps = [dict(x) for x in m["steps"] if isinstance(x, dict)]
            self._render_steps()
        st = (m.get("source") or {}).get("status")
        if st and hasattr(self, "w_status") and st in deln.STATUSES:
            self.w_status.value = st

    def _names(self, meta):
        name, folder = super()._names(meta)
        if not self.w_folder.value.strip() and folder.startswith("tem/") and self.technique != "em":
            folder = f"{self.technique}/{folder[4:]}"
        return name, folder

    def prepare(self, report=False, conversion=None, steps=None, in_nomad=None):
        with self.lock:
            n_data = sum(1 for f in self.files.values() if not f["name"].lower().endswith(self.SIDE_FILES))
        if not n_data and hasattr(self, "w_status") and self.w_status.value == "measured" and \
                self._ingest.previous is None:
            self.w_status.value = "planned"
        attach = {a for s in self._steps for a in s.get("attachments") or []}
        meta = self.get_meta()
        if attach:
            name, folder = self._names(meta)
            orig = self.w_orig_name.value.strip().strip("/") or ding.ORIGINALS if self.w_orig.value else ""
            for s in self._steps:
                s["attachments"] = [f"{folder}/{orig}/{a}".replace("//", "/") if "/" not in a else a
                                    for a in s.get("attachments") or []]
        try:
            return super().prepare(report=report, conversion=conversion, steps=steps, in_nomad=in_nomad)
        finally:
            for s in self._steps:
                s["attachments"] = [a.rsplit("/", 1)[-1] for a in s.get("attachments") or []]

    # ------------------------------------------------------------------ tab 6: overview, add data later
    def _overview_tab(self):
        self.w_ov_status = W.Dropdown(options=[("all", "")] + [(s, s) for s in deln.STATUSES], value="",
                                      layout=_L(width="150px"))
        self.w_ov_tag = W.Text(placeholder="tag", layout=_L(width="150px"))
        self.w_ov_tech = W.Dropdown(options=[("all", "")] + [(t.id, t.id) for t in tq.TECHNIQUES.values()],
                                    value="", layout=_L(width="120px"))
        b = W.Button(description="List the entries", icon="list", layout=_L(width="160px"))
        b.on_click(lambda _: threading.Thread(target=self.overview, daemon=True).start())
        for w in (self.w_ov_status, self.w_ov_tech):
            w.observe(lambda _ch: self._render_overview(), names="value")
        self.w_ov_tag.observe(lambda _ch: self._render_overview(), names="value")
        self.w_ov_table = W.HTML()
        self.w_ov_sel = W.Dropdown(options=[], layout=_L(width="520px"))
        b_load = W.Button(description="Add data to this entry", icon="plus-square", layout=_L(width="200px"),
                          tooltip="load its metadata into tab 2 and its folder / name into tab 4; files added in "
                                  "tab 1 are added to the entry (and converted) when you upload")
        b_load.on_click(lambda _: threading.Thread(target=self.load_entry, args=(self.w_ov_sel.value,),
                                                   daemon=True).start())
        b_new = W.Button(description="New data set", icon="file", layout=_L(width="140px"),
                         tooltip="stop adding to the loaded entry: the next upload makes a new entry")
        b_new.on_click(lambda _: self.new_entry())
        self.w_ov_msg = W.HTML()
        return W.VBox([
            W.HTML("<small>The ELN entries (measurements) of the project chosen in tab 4 — with their technique, "
                   "status and tags. Choose one to add data to it later: its metadata are loaded, the files of tab 1 "
                   "go into its folder and are converted with its metadata.</small>"),
            W.HBox([W.HTML("status", layout=_L(width="50px")), self.w_ov_status, W.HTML("&nbsp;tag&nbsp;"),
                    self.w_ov_tag, W.HTML("&nbsp;technique&nbsp;"), self.w_ov_tech, b]),
            self.w_ov_table, W.HBox([self.w_ov_sel, b_load, b_new]), self.w_ov_msg])

    def _project(self):
        t = self.target
        uid = t.upload_id if not t.new_project else ""
        return (self.out or self.client), uid

    def overview(self):
        cl, uid = self._project()
        if not cl or not uid:
            self.w_ov_msg.value = _ok("choose an existing NOMAD project in tab 4 (or tab 1)", False)
            return []
        try:
            rows = entries.project_entries(cl, uid)
        except Exception as e:  # noqa: BLE001
            self.w_ov_msg.value = _ok(f"cannot list the entries: {e}", False)
            return []
        for r in rows:                     # status / technique: from the archive (only the needed part)
            try:
                a = cl._req("POST", f"/entries/{r['entry_id']}/archive/query",
                            data=__import__("json").dumps({"required": {"data": {"status": "*", "technique": "*",
                                                                                  "tags": "*", "datetime": "*",
                                                                                  "data_files": "*",
                                                                                  "nexus_files": "*"}}}).encode(),
                            ctype="application/json")
                d = (((a.get("data") or {}).get("archive") or {}).get("data") or {})
            except Exception:  # noqa: BLE001
                d = {}
            r.update(status=d.get("status") or "", technique=d.get("technique") or
                     ("em" if "TEM" in r["entry_type"] else ""), tags=d.get("tags") or r.get("tags") or [],
                     datetime=d.get("datetime") or "", n_files=len(d.get("data_files") or []),
                     n_nexus=len(d.get("nexus_files") or []))
        self._overview = rows
        self._render_overview()
        return rows

    def _filtered(self):
        st, tag, tech = self.w_ov_status.value, self.w_ov_tag.value.strip().lower(), self.w_ov_tech.value
        return [r for r in self._overview if (not st or r.get("status") == st) and
                (not tag or any(tag in str(x).lower() for x in r.get("tags") or [])) and
                (not tech or r.get("technique") == tech)]

    def _render_overview(self):
        rows = self._filtered()
        gui = getattr(self.out or self.client, "gui_url", None)
        tr = []
        for r in rows:
            link = ""
            try:
                base = gui(r["upload_id"]) if gui else ""
                link = f"<a href='{html.escape(base)}/entry/id/{html.escape(r['entry_id'])}' target='_blank'>open</a>" \
                    if base else ""
            except Exception:  # noqa: BLE001
                link = ""
            tr.append(f"<tr><td>{html.escape(str(r['name']))}</td><td>{html.escape(r.get('technique') or '')}</td>"
                      f"<td>{html.escape(r.get('status') or '')}</td><td>{html.escape(', '.join(r.get('tags') or []))}"
                      f"</td><td>{html.escape(str(r.get('datetime') or r.get('created') or '')[:16])}</td>"
                      f"<td>{r.get('n_files', 0)} / {r.get('n_nexus', 0)}</td><td>{link}</td></tr>")
        self.w_ov_table.value = (
            "<table style='font-size:12px;border-collapse:collapse'><tr style='background:#f3f3f3'><th>entry</th>"
            "<th>technique</th><th>status</th><th>tags</th><th>date</th><th>files / NeXus</th><th></th></tr>"
            + "".join(tr) + "</table>" if tr else "<small>no entries (with this filter)</small>")
        self.w_ov_sel.options = [(f"{r['name']} — {r.get('mainfile')}", i) for i, r in enumerate(self._overview)
                                 if r in rows]

    def load_entry(self, i):
        """Load an existing ELN entry to add data to it."""
        if i is None or not 0 <= i < len(self._overview):
            return None
        r = self._overview[i]
        cl = self.out or self.client
        try:
            arch = entries.raw_archive(cl, r["upload_id"], r["mainfile"])
        except Exception as e:  # noqa: BLE001
            self.w_ov_msg.value = _ok(f"cannot read {r['mainfile']}: {e}", False)
            return None
        d = arch.get("data") or {}
        tech = d.get("technique") or ("em" if d.get("m_def") == emeln.PLUGIN_SECTION else "")
        if tech in tq.TECHNIQUES and (tech != self.technique or d.get("definition") not in (None, self.nxdl)):
            self.set_technique(tech, d.get("definition") or "")
        meta = self.elnm.meta_from_archive(arch)
        eln_data = d.get("eln_data_file")
        if eln_data and self.technique != "em":           # the form exactly as it was (data_assistant block)
            try:
                raw = cl._req("GET", f"/uploads/{r['upload_id']}/raw/{cl._qp(eln_data)}", raw=True)
                ed = yaml.safe_load(raw.decode("utf-8")) or {}
                meta = self.md.merge(self.md.from_eln_data(ed), meta)
            except Exception:  # noqa: BLE001
                pass
        self.set_meta(self.md.merge(self.md.empty(), meta, overwrite=True))
        folder = os.path.dirname(r["mainfile"])
        base = os.path.basename(r["mainfile"])[: -len(".archive.yaml")]
        self.w_folder.value, self.w_name.value = folder, base
        self._ingest.previous = arch if self.technique != "em" else None
        self._adding_to = r
        if "measured" in deln.STATUSES and self.w_status.value == "planned":
            self.w_status.value = "measured"
        self.w_ov_msg.value = _ok(f"adding to <b>{html.escape(str(r['name']))}</b> (folder {html.escape(folder)}): "
                                  f"add the files in tab 1, then upload in tab 4")
        return meta

    def new_entry(self):
        self._ingest.previous = None
        self._adding_to = None
        self.w_name.value = ""
        self.w_ov_msg.value = "<small>the next upload makes a new entry</small>"

    # ------------------------------------------------------------------ chatbot
    def _chat_context(self):
        return AssistantContext(self)


def show(**kw):
    app = DataAssistantApp(**kw)
    from IPython.display import display
    display(app.ui)
    return app
