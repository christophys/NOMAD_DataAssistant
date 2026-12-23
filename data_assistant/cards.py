# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The blocks of tab 2 for one sample and one instrument (with its technique), shown only when needed.

Each card edits one dict of ``meta['samples']`` / ``meta['instruments']`` (:mod:`data_assistant.model`); the
suggestions of its combo boxes come from the ontologies (:mod:`data_assistant.ontology`: CHAMEO and MWO), and the
IRI of a chosen term is stored with the value.  Cards are collapsible; the many fields of a technique are in a
closed accordion and custom fields are added one by one.
"""
from __future__ import annotations

import copy
import html
import threading

import ipywidgets as W

from emingest import richtext
from emingest.app import MARK, _L, _ok

from . import entries, model, ontology
from . import techniques as tq

LAB = "150px"


def _row(label, w, help_="", level=None):
    mark = MARK[level] + " " if level else ""
    items = [W.HTML(f"{mark}{html.escape(label)}", layout=_L(width=LAB)), w]
    if help_:
        items.append(W.HTML(f"<small style='color:#888'>{help_}</small>", layout=_L(width="380px")))
    return W.HBox(items)


def _combo(options, placeholder="", width="330px", value=""):
    return W.Combobox(options=list(options), value=value or "", placeholder=placeholder, ensure_option=False,
                      layout=_L(width=width))


def _term_info(label, *kinds):
    t = ontology.lookup(label, *kinds)
    if not t:
        hits = ontology.search(label, *kinds, limit=3) if label else []
        return "", ("<small style='color:#999'>suggestions: " + html.escape("; ".join(h["label"] for h in hits)) +
                    "</small>" if hits else "<small style='color:#999'>own term (no ontology IRI)</small>"
                    if label else "")
    iri = t.get("iri") or t.get("technique_iri") or ""
    if not iri:
        return "", "<small style='color:#999'>suggested term (no ontology IRI)</small>"
    link = f" <a href='{html.escape(iri)}' target='_blank' style='color:#888'>{html.escape(t['source'])}</a>" if iri \
        else f" <span style='color:#888'>{html.escape(t['source'])}</span>"
    d = html.escape((t.get("definition") or "")[:160])
    return iri, f"<small>{link}{(' — ' + d) if d else ''}</small>"


class CustomFields:
    """Rows name / value / unit with suggestions (MWO properties and identifiers, common parameters, units)."""

    def __init__(self, on_change, kinds=("property", "identifier", "parameter"), what="field"):
        self.on_change, self.kinds = on_change, kinds
        self.box = W.VBox()
        self.rows = []
        b = W.Button(description=f"add {what}", icon="plus", layout=_L(width="140px"),
                     tooltip="a field of your own: name (with suggestions from the ontologies), value and unit")
        b.on_click(lambda _: self.add())
        self.widget = W.VBox([self.box, W.HBox([W.HTML("", layout=_L(width=LAB)), b])])
        self._names = ontology.labels(*kinds)

    def add(self, name="", value="", unit=""):
        wn = _combo(self._names, "name, e.g. magnification", "230px", name)
        wv = W.Text(value=str(value or ""), placeholder="value", layout=_L(width="170px"))
        wu = _combo(ontology.UNITS, "unit", "90px", unit)
        info = W.HTML()
        rm = W.Button(icon="times", layout=_L(width="34px"), tooltip="remove")
        row = W.HBox([W.HTML("", layout=_L(width=LAB)), wn, wv, wu, rm, info])
        rec = (row, wn, wv, wu, info)

        def changed(_ch=None):
            info.value = _term_info(wn.value, *self.kinds)[1] if wn.value else ""
            self.on_change()
        for w in (wn, wv, wu):
            w.observe(changed, names="value")
        rm.on_click(lambda _: self.remove(rec))
        self.rows.append(rec)
        self.box.children = tuple(r[0] for r in self.rows)
        changed()
        return rec

    def remove(self, rec):
        self.rows = [r for r in self.rows if r is not rec]
        self.box.children = tuple(r[0] for r in self.rows)
        self.on_change()

    def get(self):
        out = []
        for _row_, wn, wv, wu, _i in self.rows:
            if wn.value.strip() or wv.value.strip():
                iri = _term_info(wn.value.strip(), *self.kinds)[0]
                out.append({"name": wn.value.strip(), "value": wv.value.strip(), "unit": wu.value.strip(),
                            "iri": iri})
        return out

    def set(self, items):
        self.rows = []
        self.box.children = ()
        for x in items or []:
            if isinstance(x, dict):
                self.add(x.get("name", ""), x.get("value", ""), x.get("unit", ""))


class _Card:
    kind = "card"

    def __init__(self, app, data, index):
        self.app, self.index = app, index
        self.data = copy.deepcopy(data)
        self._quiet = False
        self.w_title = W.HTML()
        self.b_toggle = W.Button(icon="chevron-up", layout=_L(width="34px"), tooltip="fold / unfold")
        self.b_remove = W.Button(icon="trash", layout=_L(width="34px"), tooltip=f"remove this {self.kind}")
        self.b_toggle.on_click(lambda _: self.toggle())
        self.b_remove.on_click(lambda _: self.app.remove_card(self))
        self.body = W.VBox()
        self.widget = W.VBox([W.HBox([self.b_toggle, self.w_title, self.b_remove]), self.body],
                             layout=_L(border="1px solid #d9d9d9", padding="4px 6px", margin="4px 0"))

    def toggle(self, open_=None):
        show = (self.body.layout.display == "none") if open_ is None else open_
        self.body.layout.display = None if show else "none"
        self.b_toggle.icon = "chevron-up" if show else "chevron-down"

    def changed(self, *_):
        if not self._quiet:
            self.app._card_changed(self)

    def _link_block(self, role):
        self.w_lq = W.Text(placeholder=f"name / lab ID of an existing {role} entry in NOMAD", layout=_L(width="300px"))
        b = W.Button(description="search", icon="search", layout=_L(width="90px"))
        self.w_lsel = W.Dropdown(options=[], layout=_L(width="330px"))
        b_use = W.Button(description="use it", icon="link", layout=_L(width="80px"),
                         tooltip=f"link this {role} entry (no new entry is made; its fields fill the form)")
        b_un = W.Button(description="unlink", icon="unlink", layout=_L(width="80px"))
        self.w_lmsg = W.HTML()
        b.on_click(lambda _: threading.Thread(target=self._search, args=(role,), daemon=True).start())
        b_use.on_click(lambda _: threading.Thread(target=self._use, args=(role,), daemon=True).start())
        b_un.on_click(lambda _: self._unlink())
        self._hits = []
        return W.VBox([_row("NOMAD entry", W.HBox([self.w_lq, b])), _row("", W.HBox([self.w_lsel, b_use, b_un])),
                       _row("", self.w_lmsg)])

    def _search(self, role):
        cl = self.app.out or self.app.client
        if not cl:
            self.w_lmsg.value = _ok("connect to NOMAD first", False)
            return
        try:
            self._hits = entries.search(cl, self.w_lq.value, role)
        except Exception as e:  # noqa: BLE001
            self.w_lmsg.value = _ok(f"search failed: {e}", False)
            return
        self.w_lsel.options = [(entries.describe(r), i) for i, r in enumerate(self._hits)]
        self.w_lmsg.value = f"<small>{len(self._hits)} entr{'y' if len(self._hits) == 1 else 'ies'}</small>"

    def _use(self, role):
        i = self.w_lsel.value
        if i is None or not self._hits:
            return
        r = self._hits[i]
        self.link({"name": r["name"], "reference": r["reference"], "entry_id": r["entry_id"],
                   "upload_id": r["upload_id"], "role": role})

    def link(self, x, fill=True):
        self.data["link"] = {k: v for k, v in x.items() if v}
        self._show_link()
        if fill:
            cl = self.app.out or self.app.client
            a = entries.archive(cl, x["reference"]) if cl else None
            if a:
                self.fill_from_archive(a)
        self.changed()

    def _unlink(self):
        self.data["link"] = None
        self._show_link()
        self.changed()

    def _show_link(self):
        x = self.data.get("link")
        self.w_lmsg.value = (f"<small>✔ linked to <b>{html.escape(x.get('name') or x['reference'])}</b>: no new "
                             f"{self.kind} entry is made</small>" if x else "")

    def fill_from_archive(self, a):
        pass


class SampleCard(_Card):
    kind = "sample"

    def __init__(self, app, data, index):
        super().__init__(app, data, index)
        ch = self.changed
        self.w = {k: W.Text(layout=_L(width="330px")) for k in ("name", "identifier_sample", "chemical_formula",
                                                                 "atom_types", "preparation_date")}
        self.w["physical_form"] = _combo(ontology.PHYSICAL_FORMS, "e.g. thin film")
        self.w["sample_type"] = _combo(ontology.labels("sample type"), "CHAMEO: e.g. prepared sample")
        self.w["material_state"] = _combo(ontology.labels("material state"), "MWO: e.g. annealed material state")
        self.w["is_simulation"] = W.Checkbox(description="simulated data", indent=False)
        self.w["history"] = W.Textarea(placeholder="origin, synthesis / growth, preparation, storage ...",
                                       layout=_L(width="720px", height="60px"))
        self.w_info = {k: W.HTML() for k in ("sample_type", "material_state")}
        for k, w in self.w.items():
            w.observe(ch, names="value")
        for k in self.w_info:
            self.w[k].observe(lambda _c, k=k: setattr(self.w_info[k], "value",
                                                      _term_info(self.w[k].value, k.replace("_", " "))[1]),
                              names="value")
        self.w_parents = W.HTML()
        self.w_pq = W.Text(placeholder="parent sample: NOMAD link / reference", layout=_L(width="300px"))
        b_p = W.Button(description="add parent", icon="plus", layout=_L(width="110px"))
        b_p.on_click(lambda _: self.add_parent(self.w_pq.value))
        self.custom = CustomFields(ch, ("property", "identifier", "parameter"), "property")
        ph = {"name": "", "identifier_sample": "lab / sample database ID", "chemical_formula": "e.g. SrTiO3",
              "atom_types": "e.g. Sr, Ti, O", "preparation_date": "YYYY-MM-DD"}
        for k, p in ph.items():
            self.w[k].placeholder = p
        self.more = W.Accordion(children=[W.VBox([
            self._link_block("sample"), _row("Sample ID", self.w["identifier_sample"]),
            _row("Kind of sample", self.w["sample_type"]), _row("", self.w_info["sample_type"]),
            _row("Material state", self.w["material_state"]), _row("", self.w_info["material_state"]),
            _row("Preparation date", self.w["preparation_date"]), _row("", self.w["is_simulation"]),
            _row("History", self.w["history"]),
            _row("Parent samples", W.VBox([self.w_parents, W.HBox([self.w_pq, b_p])])),
            W.HTML("<small style='margin-left:150px;color:#666'>properties of the sample (MWO: grain size, "
                   "density, porosity, CAS number ...)</small>"), self.custom.widget])])
        self.more.selected_index = None
        self.body.children = [
            _row("Name", self.w["name"], level=model.RECOMMENDED),
            _row("Chemical formula", self.w["chemical_formula"]), _row("Elements", self.w["atom_types"]),
            _row("Physical form", self.w["physical_form"]), self.more]
        self.set(self.data)

    def add_parent(self, text):
        up, eid = entries.parse_reference(text)
        if not eid:
            return None
        x = {"name": text if not up else eid, "reference": entries.reference(up, eid) if up else text,
             "role": "parent sample"}
        self.data.setdefault("parents", []).append(x)
        self.w_pq.value = ""
        self._show_parents()
        self.changed()
        return x

    def _show_parents(self):
        ps = self.data.get("parents") or []
        self.w_parents.value = "<small>" + "<br>".join(html.escape(p.get("name") or p["reference"]) for p in ps) + \
            "</small>" if ps else "<small style='color:#999'>none</small>"

    def get(self):
        d = dict(self.data)
        for k, w in self.w.items():
            v = w.value
            d[k] = v.strip() if isinstance(v, str) else v
        d["history"] = richtext.sanitize(richtext.from_text(d["history"])) if d["history"] and "<" not in d["history"] \
            else d["history"]
        for k in ("sample_type", "material_state"):
            d[f"{k}_iri"] = _term_info(d[k], k.replace("_", " "))[0] if d[k] else ""
        d["custom"] = self.custom.get()
        return d

    def set(self, d):
        self._quiet = True
        try:
            self.data = copy.deepcopy(model.new_sample(**{k: v for k, v in (d or {}).items()}))
            for k, w in self.w.items():
                v = self.data.get(k)
                if isinstance(w, W.Checkbox):
                    w.value = bool(v)
                elif k == "history":
                    w.value = richtext.to_text(v or "")
                else:
                    w.value = "" if v is None else str(v)
            self.custom.set(self.data.get("custom"))
            self._show_link()
            self._show_parents()
        finally:
            self._quiet = False
        self.title()

    def title(self):
        n = self.w["name"].value or (self.data.get("link") or {}).get("name") or "(no name yet)"
        self.w_title.value = f"<b style='font-size:13px'>Sample {self.index + 1}: {html.escape(n)}</b>"
        if hasattr(self, "more"):
            filled = sum(1 for k in ("identifier_sample", "sample_type", "material_state", "preparation_date",
                                     "history") if self.w[k].value) + len(self.custom.rows) + \
                len(self.data.get("parents") or []) + (1 if self.data.get("link") else 0)
            self.more.set_title(0, "NOMAD entry, IDs, kind, material state, preparation, history, parents, properties"
                                + (f" ({filled} filled)" if filled else ""))

    def changed(self, *_):
        self.title()
        super().changed()

    def fill_from_archive(self, a):
        s = entries.sample_meta(a)
        cur = self.get()
        cur.update({k: v for k, v in s.items() if v not in (None, "")})
        link = self.data.get("link")
        self.set(cur)
        self.data["link"] = link
        self._show_link()


class InstrumentCard(_Card):
    kind = "instrument"

    def __init__(self, app, data, index):
        super().__init__(app, data, index)
        ch = self.changed
        self.w_tech = W.Dropdown(options=tq.choices() + [("Custom technique (ontology or free text)", model.CUSTOM)],
                                 layout=_L(width="420px"))
        self.w_nxdl = W.Dropdown(options=[], layout=_L(width="220px"))
        self.w_method = _combo(ontology.labels("technique"), "CHAMEO technique, e.g. Optical microscopy", "420px")
        self.w_method_info = W.HTML()
        self.w_type = _combo(ontology.labels("instrument", "hardware", "device"),
                             "e.g. Optical microscope, Raman spectrometer")
        self.w_type_info = W.HTML()
        self.w = {k: W.Text(layout=_L(width="330px")) for k in model.INSTRUMENT_KEYS}
        self.w_files = W.SelectMultiple(options=[], rows=3, layout=_L(width="420px"))
        self.w_sample = W.Dropdown(options=[], layout=_L(width="330px"))
        self.custom = CustomFields(ch, ("parameter", "property"), "field")
        self.w_tfields = W.VBox()
        self.tw = {}
        self.w_tech.observe(lambda _c: self._technique_changed(), names="value")
        self.w_nxdl.observe(lambda _c: self._nxdl_changed(), names="value")
        self.w_method.observe(lambda _c: (setattr(self.w_method_info, "value",
                                                  _term_info(self.w_method.value, "technique")[1]), ch()),
                              names="value")
        self.w_type.observe(lambda _c: (setattr(self.w_type_info, "value",
                                                _term_info(self.w_type.value, "instrument", "hardware",
                                                           "device")[1]), ch()), names="value")
        for w in self.w.values():
            w.observe(ch, names="value")
        self.w_files.observe(lambda _c: self._files_changed(), names="value")
        self.w_sample.observe(ch, names="value")
        for k, p in (("name", "name in your lab, e.g. 'Raman 2 (room 3.07)'"), ("vendor", "manufacturer"),
                     ("location", "lab / institute"), ("identifier", "persistent ID")):
            self.w[k].placeholder = p
        self.w_term_row = W.VBox([_row("Ontology term", self.w_method), _row("", self.w_method_info)])
        self.more = W.Accordion(children=[W.VBox([
            self._link_block("instrument"), W.HTML(""),
            _row("Kind of instrument", self.w_type), _row("", self.w_type_info),
            _row("Serial number", self.w["serial_number"]), _row("Location", self.w["location"]),
            _row("Instrument ID", self.w["identifier"])])])
        self.more.selected_index = None
        self.body.children = [
            _row("Technique", W.HBox([self.w_tech, W.HTML("&nbsp;NeXus&nbsp;"), self.w_nxdl])),
            self.w_term_row,
            _row("Name", self.w["name"], level=model.RECOMMENDED),
            _row("Vendor / model", W.HBox([self.w["vendor"], self.w["model"]])),
            _row("Data files", self.w_files, "files of tab 1 measured with it (chosen from the technique the files "
                                             "were recognised as; change as needed)"),
            _row("Sample", self.w_sample), self.more,
            self.w_tfields,
            W.HTML("<small style='margin-left:150px;color:#666'>settings and parameters of your own (suggestions: "
                   "common parameters, MWO properties)</small>"), self.custom.widget]
        self.w["vendor"].layout.width = self.w["model"].layout.width = "200px"
        self.w["model"].placeholder = "model"
        self.set(self.data)

    # technique and definition
    def _nxdl_options(self, tech):
        if tech == model.CUSTOM:
            return [("no NeXus conversion", "")] + [(d, d) for d in self.app.NEXUS_DEFINITIONS]
        t = tq.TECHNIQUES[tech]
        opts = list(t.nxdls)
        if tech == "generic":
            opts += [d for d in self.app.NEXUS_DEFINITIONS if d not in opts]
        return [(d, d) for d in opts]

    def _technique_changed(self):
        if self._quiet:
            return
        tech = self.w_tech.value
        cur = self.get()
        new = model.new_instrument(tech)
        for k in model.INSTRUMENT_KEYS + ["files", "files_manual", "sample", "custom", "link", "instrument_type",
                                          "instrument_type_iri"]:
            new[k] = cur.get(k, new.get(k))
        if tech == model.CUSTOM:
            new["method"], new["method_iri"] = "", ""
        self.set(new)
        self.changed()

    def _nxdl_changed(self):
        if self._quiet:
            return
        cur = self.get()
        if cur["technique"] not in (model.CUSTOM,):
            from . import ontology as on
            term = on.technique_term(cur["technique"], cur["nxdl"])
            if term:
                cur["method"], cur["method_iri"] = term["label"], term["iri"]
            if cur["technique"] == "spm":
                cur["fields"] = model.new_instrument("spm", cur["nxdl"])["fields"] | {
                    k: v for k, v in cur["fields"].items() if v}
        self.set(cur)
        self.changed()

    def _files_changed(self):
        if not self._quiet:
            self.data["files_manual"] = True
            self.changed()

    def _build_tfields(self):
        tech, nxdl = self.data.get("technique"), self.data.get("nxdl")
        self.tw = {}
        if tech == "em":
            specs = [dict(key=k, label=lab, level=lev, type=typ, example="", unit="", group="electron microscope")
                     for k, lab, lev, typ, _h in model.em_fields()]
        else:
            p = model.card_profile(self.data)
            specs = (p.tfields + p.nfields) if p is not None and hasattr(p, "tfields") else []
        groups = {}
        for f in specs:
            typ = f["type"]
            if typ == "bool":
                w = W.Checkbox(value=False, indent=False)
            elif str(typ).startswith("choice:"):
                w = W.Dropdown(options=typ[7:].split("|"), layout=_L(width="330px"))
            else:
                ex = f.get("example")
                ph = "" if ex in (None, "") else (", ".join(map(str, ex)) if isinstance(ex, list) else str(ex))
                w = W.Text(placeholder=("e.g. " + ph)[:80] if ph else "", layout=_L(width="330px"))
            w.observe(self.changed, names="value")
            self.tw[f["key"]] = w
            unit = f" ({f['unit']})" if f.get("unit") else ""
            groups.setdefault(f["group"], []).append(
                W.HBox([W.HTML(f"{MARK[f['level']]} {html.escape(f['label'])}{html.escape(unit)}",
                               layout=_L(width="260px")), w]))
        if not groups:
            self.w_tfields.children = []
            return
        acc = W.Accordion(children=[W.VBox(rows) for rows in groups.values()])
        for i, g in enumerate(groups):
            n = len(groups[g])
            acc.set_title(i, f"{g.replace('_', ' ')} ({n} field{'s' if n != 1 else ''})")
        acc.selected_index = None
        t = tq.TECHNIQUES.get(tech)
        self.w_tfields.children = [W.HTML(f"<small style='margin-left:150px;color:#666'>fields of "
                                          f"{html.escape(t.label if t else 'the definition')} ({html.escape(nxdl or '')}"
                                          f"): many come from the data files — fill in what they do not have</small>"),
                                   W.HBox([W.HTML("", layout=_L(width=LAB)), acc])]

    def get(self):
        d = dict(self.data)
        d["technique"] = self.w_tech.value
        d["nxdl"] = self.w_nxdl.value or ""
        d["method"] = self.w_method.value.strip()
        d["method_iri"] = _term_info(d["method"], "technique")[0] if d["method"] else ""
        d["instrument_type"] = self.w_type.value.strip()
        d["instrument_type_iri"] = _term_info(d["instrument_type"], "instrument", "hardware", "device")[0] \
            if d["instrument_type"] else ""
        for k, w in self.w.items():
            d[k] = w.value.strip()
        d["files"] = list(self.w_files.value)
        d["sample"] = self.w_sample.value if self.w_sample.value is not None else 0
        f = dict(d.get("fields") or {})
        for k, w in self.tw.items():
            v = w.value
            f[k] = v.strip() if isinstance(v, str) else v
        d["fields"] = f
        d["custom"] = self.custom.get()
        return d

    def set(self, d):
        old = (self.data.get("technique"), self.data.get("nxdl"))
        self._quiet = True
        try:
            self.data = copy.deepcopy(d)
            tech = d.get("technique") or "generic"
            self.w_tech.value = tech
            opts = self._nxdl_options(tech)
            self.w_nxdl.options = opts
            vals = [v for _l, v in opts]
            self.w_nxdl.value = d.get("nxdl") if d.get("nxdl") in vals else vals[0]
            self.data["nxdl"] = self.w_nxdl.value
            self.w_method.value = d.get("method") or ""
            self.w_method_info.value = _term_info(self.w_method.value, "technique")[1] if self.w_method.value else ""
            self.w_type.value = d.get("instrument_type") or ""
            for k, w in self.w.items():
                w.value = str(d.get(k) or "")
            if not self.tw or old != (tech, self.data["nxdl"]):
                self._build_tfields()
            for k, w in self.tw.items():
                v = (d.get("fields") or {}).get(k)
                if v is None:
                    continue
                if isinstance(w, W.Checkbox):
                    w.value = bool(v)
                elif isinstance(w, W.Dropdown):
                    if str(v) in w.options:
                        w.value = str(v)
                else:
                    w.value = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
            self.custom.set(d.get("custom"))
            self.refresh_files()
            self.refresh_samples()
            self._show_link()
        finally:
            self._quiet = False
        self.title()

    def refresh_files(self):
        names = self.app.file_names()
        q = self._quiet
        self._quiet = True
        try:
            self.w_files.options = names
            self.w_files.value = tuple(f for f in self.data.get("files") or [] if f in names)
        finally:
            self._quiet = q

    def refresh_samples(self):
        labels = self.app.sample_labels()
        q = self._quiet
        self._quiet = True
        try:
            self.w_sample.options = [(lab, i) for i, lab in enumerate(labels)] or [("(no sample)", 0)]
            s = self.data.get("sample") or 0
            self.w_sample.value = s if 0 <= s < max(1, len(labels)) else 0
        finally:
            self._quiet = q

    def title(self):
        d = self.get() if hasattr(self, "tw") else self.data
        if hasattr(self, "more"):
            custom = d.get("technique") == model.CUSTOM
            self.w_term_row.layout.display = None if custom or d.get("method") != (
                ontology.technique_term(d.get("technique"), d.get("nxdl")) or {}).get("label") else "none"
            filled = sum(1 for k in ("instrument_type", "serial_number", "location", "identifier") if d.get(k)) + \
                (1 if d.get("link") else 0)
            self.more.set_title(0, "NOMAD instrument entry, kind of instrument, serial number, location, ID" +
                                (f" ({filled} filled)" if filled else ""))
        nf = len(d.get("files") or [])
        conv = " → NeXus" if model.converts(d) and nf else ""
        self.w_title.value = (f"<b style='font-size:13px'>{html.escape(model.card_label(d, self.index + 1))}</b>"
                              f" <small style='color:#666'>{nf} file{'s' if nf != 1 else ''}{conv}</small>")

    def changed(self, *_):
        if not self._quiet:
            self.title()
        super().changed()

    def fill_from_archive(self, a):
        ins, settings, tech = entries.instrument_meta(a)
        d = (a or {}).get("data") or {}
        cur = self.get()
        link = cur.get("link")
        if tech in tq.TECHNIQUES and tech != cur["technique"] and not cur.get("files"):
            keep = {k: cur[k] for k in ("files", "sample", "custom")}
            cur = model.new_instrument(tech, d.get("definition") or "")
            cur.update(keep)
        cur.update({k: v for k, v in ins.items() if v not in (None, "") and k in model.INSTRUMENT_KEYS})
        for k in ("instrument_type", "instrument_type_iri", "method", "method_iri"):
            if d.get(k):
                cur[k] = d[k]
        cus = {c["name"] for c in cur.get("custom") or []}
        for k, v in settings.items():
            if k in cur["fields"] or "::" in k:
                cur["fields"][k] = v
            elif k not in cus:
                cur.setdefault("custom", []).append({"name": k, "value": v, "unit": "", "iri": ""})
        cur["link"] = link
        self.set(cur)
