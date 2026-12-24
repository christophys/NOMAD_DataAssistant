# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The Data Assistant: the app of EMingest for data of every technique of pynxtools and its plugins, with ELN
functions.

What it adds to EMingest (:class:`emingest.app.App`, whose tabs, data sources, results block, elabFTW import,
chatbot, transfer and conversion it keeps):

* **Tab 2 in blocks that appear as needed**: the experiment (title, times, description, status, tags) is always
  there; a block per **sample** and per **instrument** (each with its technique and NeXus definition) is added by
  *Add sample* / *Add instrument*, by the files of tab 1 (one instrument block per technique recognised in them)
  or by a template / earlier data set.  An instrument can also be one of your own (*custom technique*: a term of
  the CHAMEO ontology or free text, with fields of your own).  Its many technique fields are in a closed accordion.
* **Suggestions from ontologies** (CHAMEO, the MatWerk ontology MWO; :mod:`data_assistant.ontology`) for
  techniques, kinds of instruments and samples, material states, properties, parameters, protocol steps and units;
  the IRIs of chosen terms go into the ELN entries.
* Links to NOMAD entries (an existing sample / instrument entry for a block; parent samples; related measurements,
  analyses, protocols, publications), the protocol (steps), the status, a provenance workflow; ELN entries without
  data and adding data later (tab 6 · Overview).
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import threading

import ipywidgets as W
import yaml

from emingest import metadata as emd
from emingest import naming as emnaming
from emingest import richtext
from emingest.app import MARK, App, _L, _ok

from . import __version__, entries, model, ontology
from . import eln as deln
from . import formats as dfmt
from . import ingest as ding
from . import techniques as tq
from .agent import AssistantContext, DataAssistantBot
from .cards import InstrumentCard, SampleCard, _combo, _row, _term_info

MANUAL_URL = "https://github.com/christophys/NOMAD_DataAssistant/blob/main/docs/DataAssistant_manual.pdf"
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

    def __init__(self, app):
        self.app = app

    @property
    def TOP_FOLDER(self):  # noqa: N802
        return "EM" if self.app.technique == "em" else self.app.technique.upper()

    def __getattr__(self, name):
        return getattr(emnaming, name)


class MultiConverter:
    """What tab 1 asks of the conversion: whether a file can be converted (by any technique)."""

    def convertible(self, path):
        from .convert import Converter
        n = path.lower()
        if n.endswith(ding.META_SUFFIXES + (".yaml", ".yml", ".md", ".eln")) or n.endswith(dfmt.emf.NEXUS_SUFFIXES):
            return False
        det = [t for t, s, _w in tq.detect(path) if t in tq.TECHNIQUES and s >= 4]
        return any(Converter(t).convertible(path) for t in det[:2])

    def __getattr__(self, name):
        from emingest import convert as emcv
        return getattr(emcv, name)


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
    for attr in ("description", "tooltip"):
        if isinstance(getattr(w, attr, None), str):
            try:
                setattr(w, attr, rep(getattr(w, attr)))
            except Exception:  # noqa: BLE001
                pass
    if isinstance(w, (W.RadioButtons, W.Dropdown)) and w.options and isinstance(w.options[0], tuple):
        v = w.value
        w.options = [(rep(a), b) for a, b in w.options]
        w.value = v
    for c in getattr(w, "children", ()) or ():
        _retext(c, done)


TD = "padding:2px 12px 2px 4px;border-bottom:1px solid #eee"


class DataAssistantApp(App):
    ASSISTANT = DataAssistantBot
    ALLOW_NO_FILES = True
    ACTION_ID = ding.ACTION_ID
    NEXUS_DEFINITIONS = _all_definitions()
    SIDE_FILES = App.SIDE_FILES + (".provenance.archive.yaml", ".data_assistant.yaml")

    def __init__(self, *args, technique="", nxdl="", **kw):
        self._choice = technique if technique in tq.TECHNIQUES else "auto"
        self._links, self._steps, self._overview = [], [], []
        self.sample_cards, self.instrument_cards = [], []
        self.md = model.CompositeProfile()
        self.cv = MultiConverter()
        self.formats = dfmt.Formats("")
        self._ingest = ding.Ingest()
        self.elnm = deln.ElnModule(None)
        self._naming = Naming(self)
        self._card_lock = threading.RLock()
        self.md.soft = {}
        super().__init__(*args, **kw)
        self._time_defaults()
        if technique in tq.TECHNIQUES:
            self.add_instrument(technique, nxdl)
        au = self.target.authors
        old = au.on_change
        au.on_change = lambda: (old(), self._render_users())
        self._render_users()

    def _time_defaults(self):
        """Start and end of the measurement: by default the time the dashboard was opened (replaced by the times
        of the files, a template or an import as soon as these give one)."""
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        for key in ("start_time", "end_time"):
            w = self.mw.get(("entry", key))
            if w is not None and not str(w.value or "").strip():
                w.value = now
                self.md.soft[("entry", key)] = now

    def _render_users(self):
        w = getattr(self, "w_users_note", None)
        if w is None:
            return
        names = [u.get("name") for u in self.target.authors.users() if u.get("name")]
        who = (f"<b>{html.escape(', '.join(names))}</b> — " if names else "")
        w.value = (f"<b style='font-size:14px'>Users</b> <small>{who}(name, affiliation, ORCID, e-mail) "
                   f"entered in tab 4 under <i>Authors</i>; by default the main author of your last upload in this "
                   f"browser</small>")

    # ------------------------------------------------------------------ the technique (of the first instrument)
    @property
    def technique(self):
        return self.instrument_cards[0].data.get("technique", "generic") if self.instrument_cards else "generic"

    @property
    def nxdl(self):
        return self.instrument_cards[0].data.get("nxdl", "") if self.instrument_cards else ""

    @property
    def ingest(self):
        return self._ingest

    @property
    def naming(self):
        return self._naming

    def set_technique(self, technique, nxdl="", keep=True):
        """The technique (and definition) of the first instrument (added if there is none)."""
        if not self.instrument_cards:
            return self.add_instrument(technique, nxdl)
        c = self.instrument_cards[0]
        d = c.get()
        if d.get("technique") == technique and (not nxdl or nxdl == d.get("nxdl")):
            return c
        new = model.new_instrument(technique, nxdl)
        for k in model.INSTRUMENT_KEYS + ["files", "files_manual", "sample", "custom", "link"]:
            new[k] = d.get(k, new.get(k))
        if keep:
            new["fields"].update({k: v for k, v in d.get("fields", {}).items() if k in new["fields"] and v})
        c.set(new)
        self._cards_changed()
        self.log(f"instrument 1: {tq.get(technique).label if technique in tq.TECHNIQUES else technique}"
                 f" {c.data.get('nxdl') or ''}")
        return c

    # ------------------------------------------------------------------ UI
    def _build(self, nomad_url, token):
        super()._build(nomad_url, token)
        import emingest
        hdr = W.HTML(f"<h3 style='margin:4px 0'>Data Assistant <small style='color:#777'>{__version__} "
                     f"(EMingest {emingest.__version__})</small> <small style='font-weight:normal;font-size:13px'>"
                     f"<a href='{MANUAL_URL}' target='_blank' rel='noopener'>&#128214; User guide</a></small>"
                     f"</h3><small>Data of any technique of pynxtools into NOMAD, with their metadata and ELN entries: "
                     f"add files (tab 1) — or none, for an ELN entry only —, describe the experiment, its samples and "
                     f"instruments (tab 2), upload (tab 4); the chatbot (tab 5) helps, the overview (tab 6) lists the "
                     f"entries of the project.</small>")
        self.w_tech = W.Dropdown(options=[("detect from the files", "auto")] + tq.choices(), value=self._choice,
                                 layout=_L(width="420px"))
        self.w_tech_note = W.HTML()
        self.w_tech.observe(lambda ch: self._tech_chosen(), names="value")
        tech_row = W.VBox([W.HBox([W.HTML("<b>Technique</b>", layout=_L(width="90px")), self.w_tech]),
                           self.w_tech_note],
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
        self._tech_note()

    def _target_block(self):
        from emingest.target import ResultTarget
        self.target = ResultTarget(
            self.source, store=self.store, app="data_assistant", what="data set and its conversion",
            work_dir=self.work_dir, naming_default=os.environ.get("DATA_ASSISTANT_NAMING", "off") == "on",
            show_codes=("proj", "nameabr", "exp", "sample", "version"),
            folder_hint="folder in the project (default: <technique>/<title>)",
            base_hint="base name of the ELN files (default: from the title)", on_change=self._refresh_check,
            preview=False)

    def _tech_note(self):
        if not hasattr(self, "w_tech_note"):
            return
        groups = self.file_techniques()
        parts = []
        for t, names in groups.items():
            lab = tq.TECHNIQUES[t].label if t in tq.TECHNIQUES else "other files (uploaded as they are)"
            parts.append(f"<b>{html.escape(lab)}</b>: {len(names)} file{'s' if len(names) != 1 else ''}")
        how = "recognised" if self.w_tech.value == "auto" else "set"
        self.w_tech_note.value = ("<small>" + ("; ".join(parts) + f" ({how}; tab 2 has an instrument block for each "
                                  "technique — change the assignment there)" if parts else
                                  "No files yet: describe the data set in tab 2 (add samples and instruments there); "
                                  "without files it is an ELN entry only, data can be added later (tab 6).")
                                  + "</small>")

    def _tech_chosen(self):
        self._choice = self.w_tech.value
        for c in self.instrument_cards:           # the files are assigned again (not those set by hand)
            c.data["files_manual"] = False
        self._sync_cards()

    # ------------------------------------------------------------------ files <-> instruments
    def file_names(self):
        with self.lock:
            return sorted(n for n, f in self.files.items() if not n.lower().endswith(self.SIDE_FILES))

    def file_techniques(self):
        """{technique (or '' for other files): [file names]} of the files of tab 1 (NeXus files: by definition)."""
        out = {}
        with self.lock:
            fl = [f for f in self.files.values() if f.get("ready") and
                  not f["name"].lower().endswith(self.SIDE_FILES + (".json", ".oasis.specific.yaml"))]
        for f in fl:
            det = f.get("techniques") or []
            t = ""
            if self._choice != "auto":
                t = self._choice
            elif det:
                top, score, why = det[0]
                if top == "nexus":
                    t = DEF_TO_TECH.get(str(why).replace("NeXus", "").strip(), "generic")
                elif score >= 4 or top in ("em", "apm"):
                    t = top
            out.setdefault(t, []).append(f["name"])
        return out

    def _sync_cards(self):
        """An instrument block for each technique of the files of tab 1 (and a sample block); files assigned to the
        block of their technique unless assigned by hand."""
        groups = self.file_techniques()
        with self._card_lock:
            for t, names in groups.items():
                if not t:
                    continue
                nx_def = ""
                with self.lock:
                    for n in names:
                        for tt, _s, why in self.files.get(n, {}).get("techniques") or []:
                            if tt == "nexus":
                                nx_def = str(why).replace("NeXus", "").strip()
                nxdl = nx_def if t in tq.TECHNIQUES and nx_def in tq.get(t).nxdls else \
                    (tq.spm_nxdl_for(names[0]) if t == "spm" else "")
                card = next((c for c in self.instrument_cards if c.data.get("technique") == t), None)
                if card is None:
                    empty = next((c for c in self.instrument_cards if c.data.get("technique") == "generic" and
                                  not c.data.get("files") and not any(c.get().get(k) for k in ("name", "vendor"))),
                                 None)
                    if empty is not None:
                        d = empty.get()
                        new = model.new_instrument(t, nxdl)
                        new.update({k: d[k] for k in ("custom", "sample", "link", "location", "identifier")})
                        empty.set(new)
                        card = empty
                    else:
                        card = self.add_instrument(t, nxdl, quiet=True)
                if not card.data.get("files_manual"):
                    d = card.get()
                    d["files"] = sorted(set(names))
                    card.set(d)
            for c in self.instrument_cards:
                if not c.data.get("files_manual"):
                    d = c.get()
                    keep = [n for n in d.get("files") or [] if n in groups.get(c.data.get("technique"), [])]
                    if keep != d.get("files"):
                        d["files"] = keep
                        c.set(d)
            if any(t for t in groups) and not self.sample_cards:
                self.add_sample(quiet=True)
        self._tech_note()
        self._cards_changed()

    def _after_inspect(self):
        super()._after_inspect()
        with self.lock:
            ready = all(f["ready"] for f in self.files.values())
        if ready and hasattr(self, "w_samples_box"):
            self._sync_cards()

    def _render_table_now(self):
        super()._render_table_now()
        self.w_table.value = self.w_table.value.replace("can be converted to NXem", "can be converted to NeXus")
        if hasattr(self, "w_samples_box"):
            for c in self.instrument_cards:
                c.refresh_files()
            self._render_steps()

    # ------------------------------------------------------------------ cards
    def sample_labels(self):
        return [f"Sample {i + 1}: {c.w['name'].value or (c.data.get('link') or {}).get('name') or '(no name)'}"
                for i, c in enumerate(self.sample_cards)]

    def add_sample(self, data=None, quiet=False):
        with self._card_lock:
            c = SampleCard(self, data or model.new_sample(), len(self.sample_cards))
            self.sample_cards.append(c)
        if not quiet:
            self._cards_changed()
        return c

    def add_instrument(self, technique="generic", nxdl="", data=None, quiet=False):
        with self._card_lock:
            d = data or model.new_instrument(technique, nxdl)
            c = InstrumentCard(self, d, len(self.instrument_cards))
            self.instrument_cards.append(c)
        if not quiet:
            self._cards_changed()
        return c

    def remove_card(self, card):
        with self._card_lock:
            if card in self.sample_cards:
                i = self.sample_cards.index(card)
                self.sample_cards.remove(card)
                for c in self.instrument_cards:             # the instruments' samples: indices after it shift
                    s = c.data.get("sample") or 0
                    c.data["sample"] = 0 if s == i else s - 1 if s > i else s
            elif card in self.instrument_cards:
                self.instrument_cards.remove(card)
            for lst in (self.sample_cards, self.instrument_cards):
                for i, c in enumerate(lst):
                    c.index = i
                    c.title()
        self._cards_changed()

    def _card_changed(self, card):
        if isinstance(card, SampleCard):
            for c in self.instrument_cards:
                c.refresh_samples()
        self._refresh_check()

    def _cards_changed(self):
        for c in self.instrument_cards:
            c.refresh_samples()
            c.refresh_files()
            c.title()
        self._render_cards()
        self._refresh_check()

    def _render_cards(self):
        if not hasattr(self, "w_samples_box"):
            return
        self.w_samples_box.children = [c.widget for c in self.sample_cards] or [
            W.HTML("<small style='color:#888'>no sample yet — <i>Add sample</i>, or add data files in tab 1</small>")]
        self.w_instr_box.children = [c.widget for c in self.instrument_cards] or [
            W.HTML("<small style='color:#888'>no instrument yet — <i>Add instrument</i> (one per technique; also "
                   "your own, e.g. an optical microscope), or add data files in tab 1</small>")]

    def _set_cards(self, samples, instruments):
        with self._card_lock:
            for lst, items, cls in ((self.sample_cards, samples, SampleCard),
                                    (self.instrument_cards, instruments, InstrumentCard)):
                while len(lst) > len(items):
                    lst.pop()
                for i, d in enumerate(items):
                    if i < len(lst):
                        lst[i].set(d)
                    else:
                        lst.append(cls(self, d, i))
        self._cards_changed()

    # ------------------------------------------------------------------ tab 2
    def _meta_tab(self):
        self.mw, self.rte = {}, {}
        lab = lambda t, w="150px": W.HTML(t, layout=_L(width=w))  # noqa: E731
        rows = []
        for sec, key, label, level, typ, helptext in self.md.FIELDS:
            if sec not in ("entry", "project"):
                continue
            w = self._field_widget(sec, key, typ)
            self.mw[(sec, key)] = w
            w.observe(lambda _ch: self._refresh_check(), names="value")
            rows.append(_row(label, w, html.escape(helptext), level))
        self.w_tags = W.Text(placeholder="comma-separated", layout=_L(width="330px"))
        self.w_status = W.Dropdown(options=deln.STATUSES, value="measured", layout=_L(width="160px"))
        rows += [_row("Tags", self.w_tags), _row("Status", self.w_status)]
        self.w_users = self.target.authors.w_rows
        ed = richtext.RichTextEditor(placeholder="What was measured and why; conditions, procedure, observations ...",
                                     height="110px", width="1000px")
        ed.observe(lambda _ch: self._refresh_check(), names="value")
        self.rte[("entry", "experiment_description")] = ed
        self.w_meta_src = W.Dropdown(options=[("(a *eln_data.yaml / *.archive.yaml in tab 1)", "")],
                                     layout=_L(width="420px"))
        b_load = W.Button(description="fill from file", icon="upload", layout=_L(width="130px"))
        b_load.on_click(lambda _: self._load_meta_file())
        self.w_meta_overwrite = W.Checkbox(value=False, description="overwrite filled fields", indent=False,
                                           layout=_L(width="auto"))
        self.w_check = W.HTML()
        self._components = []
        self.w_components = W.HTML()
        reuse = W.Accordion(children=[W.VBox([
            W.HBox([lab("Earlier data set:"), self.w_meta_src, self.w_meta_overwrite, b_load]),
            self._templates_box()])])
        reuse.set_title(0, "Templates and earlier data sets (fill the form; samples and instruments included)")
        reuse.selected_index = None
        self.w_samples_box, self.w_instr_box = W.VBox(), W.VBox()
        b_s = W.Button(description="Add sample", icon="plus", layout=_L(width="140px"))
        b_s.on_click(lambda _: self.add_sample())
        self.w_new_tech = W.Dropdown(options=tq.choices() + [("Custom technique (e.g. optical microscopy)",
                                                               model.CUSTOM)], layout=_L(width="380px"))
        b_i = W.Button(description="Add instrument", icon="plus", layout=_L(width="150px"))
        b_i.on_click(lambda _: self.add_instrument(self.w_new_tech.value))
        more = self._eln_block()
        self.w_users_note = W.HTML(layout=_L(margin="6px 8px 0 0"))
        self._render_cards()
        legend = W.HTML(f"<small>{MARK[self.md.REQUIRED]} required and {MARK[self.md.RECOMMENDED]} recommended (by "
                        f"the NeXus definition of the instrument's technique). Blocks for samples and instruments "
                        f"appear when files are added in tab 1, when a template is loaded, or with the buttons; the "
                        f"suggestions of the fields come from the ontologies CHAMEO and MWO (NFDI-MatWerk).</small>")
        h = lambda t, extra="": W.HTML(f"<b style='font-size:14px'>{t}</b> <small>{extra}</small>",  # noqa: E731
                                       layout=_L(margin="6px 8px 0 0"))
        return W.VBox([
            legend, self.w_check, reuse,
            h("Experiment"), W.VBox(rows), h("Description of the experiment", MARK[self.md.RECOMMENDED]), ed,
            self.w_users_note,
            W.HBox([h("Samples"), b_s]), self.w_samples_box,
            W.HBox([h("Instruments and techniques"), self.w_new_tech, b_i]), self.w_instr_box,
            more, self.w_components])

    def _eln_block(self):
        lab = lambda t, w="150px": W.HTML(t, layout=_L(width=w))  # noqa: E731
        self.w_link_role = W.Dropdown(options=["measurement", "analysis", "protocol", "publication", "other"],
                                      value="measurement", layout=_L(width="140px"))
        self.w_link_q = W.Text(placeholder="name, file or lab ID (empty: the newest)", layout=_L(width="300px"))
        b_find = W.Button(description="Search NOMAD", icon="search", layout=_L(width="140px"))
        b_find.on_click(lambda _: threading.Thread(target=self.search_links, daemon=True).start())
        self.w_link_hits = W.SelectMultiple(options=[], rows=4, layout=_L(width="640px"))
        b_add = W.Button(description="link selected", icon="link", layout=_L(width="140px"))
        b_add.on_click(lambda _: self.add_selected_links())
        self.w_link_ref = W.Text(placeholder="or paste a NOMAD entry link / reference / DOI", layout=_L(width="420px"))
        b_ref = W.Button(description="add", icon="plus", layout=_L(width="80px"))
        b_ref.on_click(lambda _: self.add_link(self.w_link_ref.value, self.w_link_role.value))
        self.w_links = W.Select(options=[], rows=3, layout=_L(width="640px"))
        b_rm = W.Button(description="remove", icon="trash", layout=_L(width="100px"))
        b_rm.on_click(lambda _: self.remove_link(self.w_links.value))
        self.w_link_msg = W.HTML()
        self.w_step_name = _combo(ontology.labels("procedure", "process"),
                                  "step (CHAMEO / MWO), e.g. Mounting, Polishing, annealing process", "330px")
        self.w_step_info = W.HTML()
        self.w_step_name.observe(lambda _c: setattr(self.w_step_info, "value", _term_info(
            self.w_step_name.value, "procedure", "process")[1] if self.w_step_name.value else ""), names="value")
        self.w_step_time = W.Text(placeholder="YYYY-MM-DD HH:MM (empty: now)", layout=_L(width="190px"))
        self.w_step_comment = W.Textarea(placeholder="what was done / observed", layout=_L(width="640px",
                                                                                          height="50px"))
        self.w_step_files = W.SelectMultiple(options=[], rows=3, layout=_L(width="420px"))
        b_step = W.Button(description="add step", icon="plus", layout=_L(width="110px"))
        b_step.on_click(lambda _: self.add_step(self.w_step_name.value, self.w_step_time.value,
                                                self.w_step_comment.value, list(self.w_step_files.value)))
        self.w_steps_list = W.Select(options=[], rows=3, layout=_L(width="640px"))
        b_step_rm = W.Button(description="remove", icon="trash", layout=_L(width="100px"))
        b_step_rm.on_click(lambda _: self.remove_step(self.w_steps_list.index))
        links = W.VBox([
            W.HBox([lab("find"), self.w_link_role, self.w_link_q, b_find]),
            W.HBox([lab(""), self.w_link_hits, b_add]), W.HBox([lab(""), self.w_link_ref, b_ref]),
            W.HBox([lab("linked"), self.w_links, b_rm]), W.HBox([lab(""), self.w_link_msg])])
        steps = W.VBox([
            W.HBox([lab("step"), self.w_step_name, self.w_step_time]), W.HBox([lab(""), self.w_step_info]),
            W.HBox([lab(""), self.w_step_comment]), W.HBox([lab("attachments"), self.w_step_files, b_step]),
            W.HBox([lab("steps"), self.w_steps_list, b_step_rm])])
        self.w_more = W.Accordion(children=[links, steps])
        self.w_more.set_title(0, "Related NOMAD entries (earlier measurements, analyses, protocols, publications)")
        self.w_more.set_title(1, "Protocol (steps with time, comment and attached files)")
        self.w_more.selected_index = None
        self._render_links()
        self._render_steps()
        return self.w_more

    # links (other than the sample / instrument entries of the blocks)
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
            self.add_link(r["reference"], self.w_link_role.value, name=r["name"])

    def add_link(self, text, role="other", name=""):
        """A link to a NOMAD entry (link, reference or DOI); sample / instrument entries go to the blocks."""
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
                    x["name"] = (a.get("data") or {}).get("name") or (a.get("metadata") or {}).get("entry_name") or eid
                except Exception:  # noqa: BLE001
                    x["name"] = eid
        if hasattr(self, "w_link_ref"):
            self.w_link_ref.value = ""
        if role == "sample":
            c = self.sample_cards[0] if self.sample_cards and not self.sample_cards[0].data.get("link") else \
                self.add_sample()
            c.link(x, fill=bool(self.out or self.client))
            return x
        if role == "instrument":
            c = next((c for c in self.instrument_cards if not c.data.get("link")), None) or self.add_instrument()
            c.link(x, fill=bool(self.out or self.client))
            return x
        if role == "parent sample":
            c = self.sample_cards[0] if self.sample_cards else self.add_sample()
            c.data.setdefault("parents", []).append({k: v for k, v in x.items() if v})
            c._show_parents()
            return x
        if any(y.get("reference") == x["reference"] and y.get("role") == x["role"] for y in self._links):
            return x
        self._links.append({k: v for k, v in x.items() if v})
        self._render_links()
        self.w_link_msg.value = f"<small>linked: {html.escape(x['role'])} {html.escape(x.get('name') or '')}</small>"
        return x

    def remove_link(self, i):
        if i is not None and 0 <= i < len(self._links):
            self._links.pop(i)
            self._render_links()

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
        nm = str(name or "step").strip()
        st = {"name": nm, "start_time": emd.to_iso(when) or emd.now_iso(), "comment": str(comment or "").strip(),
              "attachments": list(attachments), "iri": _term_info(nm, "procedure", "process")[0]}
        self._steps.append(st)
        self._steps.sort(key=lambda s: s.get("start_time") or "")
        self.w_step_name.value = self.w_step_time.value = self.w_step_comment.value = ""
        self._render_steps()
        return st

    def remove_step(self, i):
        if i is not None and 0 <= i < len(self._steps):
            self._steps.pop(i)
            self._render_steps()

    # get / set
    def get_meta(self):
        m = super().get_meta()
        comps = (m.get("sample") or {}).get("components")
        m["samples"] = [c.get() for c in self.sample_cards]
        m["instruments"] = [c.get() for c in self.instrument_cards]
        if comps and m["samples"]:
            m["samples"][0]["components"] = comps
        for k in ("sample", "instrument", "technique"):
            m.pop(k, None)
        m["links"] = [dict(x) for x in self._links]
        with self.lock:
            names = set(self.files)
        m["steps"] = [dict(s, attachments=[a for a in s.get("attachments") or [] if a in names or "/" in a])
                      for s in self._steps]
        if hasattr(self, "w_status"):
            m.setdefault("source", {})["status"] = self.w_status.value
        return model.mirrors(m)

    def set_meta(self, m):
        m = model.normalize(m)
        App.set_meta(self, m)
        if hasattr(self, "w_samples_box"):
            self._set_cards(m["samples"], m["instruments"])
        self._links = [dict(x) for x in m.get("links") or [] if isinstance(x, dict) and x.get("reference")
                       and x.get("role") not in ("sample", "instrument", "parent sample")]
        for x in m.get("links") or []:                   # links of Data Assistant 0.1 to the blocks
            if isinstance(x, dict) and x.get("role") in ("sample", "instrument", "parent sample") and \
                    x.get("reference") and hasattr(self, "w_samples_box"):
                self.add_link(x["reference"], x["role"], name=x.get("name") or "")
        self._render_links()
        if m.get("steps"):
            self._steps = [dict(x) for x in m["steps"] if isinstance(x, dict)]
            self._render_steps()
        st = (m.get("source") or {}).get("status")
        if st and hasattr(self, "w_status") and st in deln.STATUSES:
            self.w_status.value = st
        self._refresh_check()

    def _names(self, meta):
        name, folder = super()._names(meta)
        if not self.w_folder.value.strip() and folder.startswith("tem/") and self.technique != "em":
            folder = f"{self.technique}/{folder[4:]}"
        return name, folder

    def prepare(self, report=False, conversion=None, steps=None, in_nomad=None):
        if not self.file_names() and hasattr(self, "w_status") and self.w_status.value == "measured" and \
                self._ingest.previous is None:
            self.w_status.value = "planned"
        attach = {a for s in self._steps for a in s.get("attachments") or []}
        if attach:
            meta = self.get_meta()
            _name, folder = self._names(meta)
            orig = (self.w_orig_name.value.strip().strip("/") or ding.ORIGINALS) if self.w_orig.value else ""
            for s in self._steps:
                s["attachments"] = [f"{folder}/{orig}/{a}".replace("//", "/") if "/" not in a else a
                                    for a in s.get("attachments") or []]
        try:
            return super().prepare(report=report, conversion=conversion, steps=steps, in_nomad=in_nomad)
        finally:
            for s in self._steps:
                s["attachments"] = [a.rsplit("/", 1)[-1] for a in s.get("attachments") or []]

    def _run_action(self, data):
        if data.get("jobs") == []:                   # no instrument with files to convert
            self.steps.skip("action", "no data files of a technique with NeXus conversion")
            return
        super()._run_action(data)

    def _load_meta_file(self):
        n = self.w_meta_src.value
        if n and n.lower().endswith(".archive.yaml"):
            form = n[: -len(".archive.yaml")] + ".data_assistant.yaml"
            with self.lock:
                f = self.files.get(form)
            if f:
                with open(f["path"], encoding="utf-8") as fh:
                    new = deln.meta_from_archive({}, form=yaml.safe_load(fh) or {})
                self.set_meta(self.md.merge(self.get_meta(), new, overwrite=self.w_meta_overwrite.value))
                self.log(f"metadata taken from {form}")
                return
        super()._load_meta_file()

    # ------------------------------------------------------------------ tab 6: overview, add data later
    def _overview_tab(self):
        self.w_ov_status = W.Dropdown(options=[("all", "")] + [(s, s) for s in deln.STATUSES], value="",
                                      layout=_L(width="150px"))
        self.w_ov_tag = W.Text(placeholder="tag", layout=_L(width="150px"))
        self.w_ov_tech = W.Dropdown(options=[("all", "")] + [(t.id, t.id) for t in tq.TECHNIQUES.values()] +
                                    [(model.CUSTOM, model.CUSTOM)], value="", layout=_L(width="120px"))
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
            W.HTML("<small>The ELN entries (measurements) of the project chosen in tab 4 — with their techniques, "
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
        for r in rows:
            try:
                a = cl._req("POST", f"/entries/{r['entry_id']}/archive/query",
                            data=json.dumps({"required": {"data": {"status": "*", "technique": "*", "tags": "*",
                                                                   "datetime": "*", "data_files": "*",
                                                                   "nexus_files": "*", "methods": "*"}}}).encode(),
                            ctype="application/json")
                d = (((a.get("data") or {}).get("archive") or {}).get("data") or {})
            except Exception:  # noqa: BLE001
                d = {}
            techs = [m.get("technique") for m in d.get("methods") or [] if isinstance(m, dict) and m.get("technique")]
            r.update(status=d.get("status") or "", technique=", ".join(dict.fromkeys(techs)) or d.get("technique") or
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
                (not tech or tech in str(r.get("technique") or "").split(", "))]

    def _render_overview(self):
        rows = self._filtered()
        gui = getattr(self.out or self.client, "gui_url", None)
        tr = []
        for r in rows:
            try:
                base = gui(r["upload_id"]) if gui else ""
                link = f"<a href='{html.escape(base)}/entry/id/{html.escape(r['entry_id'])}' target='_blank'>open</a>" \
                    if base else ""
            except Exception:  # noqa: BLE001
                link = ""
            cells = [html.escape(str(r["name"])), html.escape(r.get("technique") or ""),
                     html.escape(r.get("status") or ""), html.escape(", ".join(r.get("tags") or [])),
                     html.escape(str(r.get("datetime") or r.get("created") or "")[:16].replace("T", " ")),
                     f"{r.get('n_files', 0)} / {r.get('n_nexus', 0)}", link]
            tr.append("<tr>" + "".join(f"<td style='{TD}'>{c}</td>" for c in cells) + "</tr>")
        heads = ("entry", "technique", "status", "tags", "date", "files / NeXus", "")
        self.w_ov_table.value = (
            "<table style='font-size:12px;border-collapse:collapse'><tr style='background:#f3f3f3'>"
            + "".join(f"<th style='{TD};text-align:left'>{h}</th>" for h in heads) + "</tr>"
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
        form = None
        f = d.get("form_file") or r["mainfile"][: -len(".archive.yaml")] + ".data_assistant.yaml"
        try:
            raw = cl._req("GET", f"/uploads/{r['upload_id']}/raw/{cl._qp(f)}", raw=True)
            form = yaml.safe_load(raw.decode("utf-8")) or None
        except Exception:  # noqa: BLE001
            form = None
        meta = deln.meta_from_archive(arch, form=form)
        if form is None and d.get("eln_data_file"):            # Data Assistant 0.1: the form in the eln_data.yaml
            try:
                raw = cl._req("GET", f"/uploads/{r['upload_id']}/raw/{cl._qp(d['eln_data_file'])}", raw=True)
                meta = self.md.merge(self.md.from_eln_data(yaml.safe_load(raw.decode("utf-8")) or {}), meta)
            except Exception:  # noqa: BLE001
                pass
        for ins in meta.get("instruments") or []:     # the earlier files are in NOMAD: the new ones come from tab 1
            ins["files"], ins["files_manual"] = [], False
        self.set_meta(self.md.merge(self.md.empty(), meta, overwrite=True))
        self._sync_cards()
        folder = os.path.dirname(r["mainfile"])
        base = os.path.basename(r["mainfile"])[: -len(".archive.yaml")]
        self.w_folder.value, self.w_name.value = folder, base
        self._ingest.previous = arch
        self._adding_to = r
        if self.w_status.value == "planned":
            self.w_status.value = "measured"
        self.w_ov_msg.value = _ok(f"adding to <b>{html.escape(str(r['name']))}</b> (folder {html.escape(folder)}): "
                                  f"add the files in tab 1, then upload in tab 4")
        return meta

    def new_entry(self):
        self._ingest.previous = None
        self._adding_to = None
        self.w_name.value = ""
        self.w_ov_msg.value = "<small>the next upload makes a new entry</small>"

    def _set_transfer(self, on):
        super()._set_transfer(on)
        note = getattr(self, "w_transfer_note", None)
        if note is not None and "NXem" in note.value:
            note.value = note.value.replace("holds NXem files", "holds NeXus files")

    def _orig_state(self):
        super()._orig_state()
        note = getattr(self, "w_orig_note", None)
        if note is not None and "NXem" in note.value:
            note.value = note.value.replace("NXem files", "NeXus files")

    # ------------------------------------------------------------------ chatbot
    def _chat_context(self):
        return AssistantContext(self)


def show(**kw):
    app = DataAssistantApp(**kw)
    from IPython.display import display
    display(app.ui)
    return app
