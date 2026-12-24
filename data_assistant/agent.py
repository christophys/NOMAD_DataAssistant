# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The chatbot of the Data Assistant: the guided dialog of EMingest, plus

* **several new projects at once** (no language model needed): names (one per line, comma-separated or a range
  such as ``Sample_{1..12}``), co-authors and -- if wanted -- an ELN entry for a planned measurement in each;
  data are added to them later (tab 6);
* **an agent** (with the language model): it plans and calls tools on the NOMAD API with the user's login --
  search entries and users, list, create, rename and share projects, read entries and files, create ELN entries,
  fill in the form, start conversions, and any other API call the token permits.  Anything that deletes,
  publishes, changes many projects or calls the API with other than GET is shown first and done only after the
  user's *yes*.

The agent talks JSON with the model (any OpenAI-compatible chat completions endpoint, no native tool calling
needed): the model answers ``{"tool": ..., "args": {...}}`` or ``{"answer": ...}``; the result of each tool goes
back to it, at most :data:`MAX_STEPS` times per request.
"""
from __future__ import annotations

import html
import json
import re
import tempfile

from emingest import assistant as ea
from emingest.app import _AppContext

from . import entries
from . import techniques as tq

MAX_STEPS = 12
BULK = 5                       # more projects than this at once: confirmation


def expand_names(text):
    """Project names from free text: one per line or comma-separated; ``Name_{1..5}`` / ``Name_{a,b}`` expand."""
    out = []
    for part in re.split(r"[\n;]+|,(?![^{]*\})", str(text or "")):
        p = part.strip().strip("-•*").strip()
        if not p:
            continue
        m = re.search(r"\{(\d+)\.\.(\d+)\}", p)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            w = len(m.group(1)) if m.group(1).startswith("0") else 0
            for i in range(a, b + 1 if b >= a else a + 1):
                out.append(p[:m.start()] + (str(i).zfill(w) if w else str(i)) + p[m.end():])
            continue
        m = re.search(r"\{([^{}]+)\}", p)
        if m:
            for x in m.group(1).split(","):
                out.append(p[:m.start()] + x.strip() + p[m.end():])
            continue
        out.append(p)
    seen, res = set(), []
    for n in out:
        if n.lower() not in seen:
            seen.add(n.lower())
            res.append(n[:200])
    return res


class AssistantContext(_AppContext):
    """What the chatbot may use and do in the Data Assistant (EMingest's context + NOMAD access)."""

    def get_meta(self):          # the launch time is no answer of the user: the chatbot still asks for the times
        return self.app.md.without_soft(self.app.get_meta())

    def set_meta(self, meta):    # ... and an unanswered time keeps the default
        cur = self.app.get_meta()
        for sec, key in self.app.md.soft:
            if not str((meta.get(sec) or {}).get(key) or "").strip() and (cur.get(sec) or {}).get(key):
                meta.setdefault(sec, {})[key] = cur[sec][key]
        super().set_meta(meta)

    def client(self):
        return self.app.out or self.app.client

    def technique(self):
        return self.app.technique, self.app.nxdl

    def set_technique(self, technique, nxdl=""):
        self.app.set_technique(technique, nxdl)
        return self.app.technique, self.app.nxdl

    def add_instrument(self, technique="generic", nxdl="", **fields):
        from . import model
        c = self.app.add_instrument(technique if technique in tq.TECHNIQUES or technique == model.CUSTOM
                                    else model.CUSTOM, nxdl)
        d = c.get()
        if technique not in tq.TECHNIQUES and technique != model.CUSTOM:
            d["method"] = technique                     # a technique of the ontology / free text
        d.update({k: str(v) for k, v in fields.items() if k in model.INSTRUMENT_KEYS + ["instrument_type", "method"]})
        c.set(d)
        return c.index, model.card_label(c.get(), c.index + 1)

    def add_sample(self, **fields):
        from . import model
        c = self.app.add_sample(model.new_sample(**{k: str(v) for k, v in fields.items() if k in model.SAMPLE_KEYS}))
        return c.index, c.w["name"].value

    def eln_entry(self, upload_id, title, technique="", status="planned", sample="", description="", folder=""):
        """An ELN entry without data in a project (a planned measurement); returns the folder in the project."""
        from emingest import richtext

        from . import ingest as ding
        from . import model
        tech = technique if technique in tq.TECHNIQUES else (self.app.technique if self.app.instrument_cards
                                                              else "")
        meta = model.CompositeProfile().empty()
        meta["entry"].update(experiment_alias=title, start_time=ea.md.now_iso(),
                             experiment_description=richtext.from_text(description) if description else "")
        meta["samples"] = [model.new_sample(name=sample)] if sample else []
        meta["instruments"] = [model.new_instrument(tech)] if tech else []
        meta["users"] = self.app.target.authors.users() or [{}]
        meta["source"]["status"] = status
        name = re.sub(r"[^\w.-]+", "_", title).strip("_") or "entry"
        folder = folder or f"{tech or 'eln'}/{name}"
        out = tempfile.mkdtemp(prefix="eln_", dir=self.app.work_dir)
        ds = ding.Ingest().build_dataset([], model.mirrors(meta), name, folder, out,
                                         schema="plugin" if self.app.w_schema.value else "core")
        self.client().upload(ds["items"], upload_id=upload_id, folder=folder, tmp_dir=self.app.work_dir)
        return folder


# ============================================================================== tools of the agent
class Tools:
    """The tools of the agent: name -> (description, args, confirm?(args) -> bool, function)."""

    def __init__(self, ctx):
        self.ctx = ctx
        c = lambda a: False  # noqa: E731
        self.spec = {
            "whoami": ("the signed-in NOMAD user", {}, c, self.whoami),
            "list_techniques": ("the techniques and their NeXus definitions", {}, c, self.list_techniques),
            "list_projects": ("the user's NOMAD projects (uploads), newest first",
                              {"name_contains": "text (optional)"}, c, self.list_projects),
            "project_info": ("details of a project: name, co-authors, published, number of entries",
                             {"upload_id": "ID"}, c, self.project_info),
            "list_files": ("files and folders of a project", {"upload_id": "ID", "path": "folder ('' = root)"}, c,
                           self.list_files),
            "search_users": ("NOMAD users whose name starts with a prefix", {"prefix": "text"}, c,
                             self.search_users),
            "search_entries": ("entries the user can see", {"text": "name / file / lab ID (optional)",
                                                            "kind": "sample|instrument|measurement|analysis|protocol|"
                                                                    "other", "upload_id": "optional"}, c,
                               self.search_entries),
            "read_entry": ("the data section of an entry (shortened)", {"entry_id": "ID"}, c, self.read_entry),
            "create_projects": ("create new projects (empty, data are added later); optionally co-authors and an "
                                "ELN entry (planned measurement) in each",
                                {"names": "list of names", "coauthors": "list of names or user IDs (optional)",
                                 "eln_entry": "true|false", "technique": "technique id (optional)"},
                                lambda a: len(a.get("names") or []) > BULK, self.create_projects),
            "rename_project": ("rename a project", {"upload_id": "ID", "name": "new name"}, c, self.rename_project),
            "add_coauthors": ("make users co-authors of a project", {"upload_id": "ID",
                                                                     "users": "list of names or user IDs"}, c,
                              self.add_coauthors),
            "create_eln_entry": ("an ELN entry without data (planned measurement) in a project",
                                 {"upload_id": "ID", "title": "text", "technique": "id", "sample": "name",
                                  "description": "text", "status": "planned|in progress|measured"}, c,
                                 self.create_eln_entry),
            "fill_form": ("fill a field of the dashboard's form (tab 2)",
                          {"section": "entry|sample|instrument|project|technique", "field": "key", "value": "text"},
                          c, self.fill_form),
            "set_technique": ("the technique of the first instrument of the form", {"technique": "id",
                                                                                     "nxdl": "optional"}, c,
                              self.set_technique),
            "add_instrument": ("add an instrument block to the form (tab 2): a technique id, or any technique "
                               "name (ontology term or free text, e.g. 'Optical microscopy') for a custom one",
                               {"technique": "id or name", "nxdl": "optional", "name": "optional",
                                "vendor": "optional", "model": "optional", "instrument_type": "optional"}, c,
                               self.add_instrument),
            "add_sample": ("add a sample block to the form (tab 2)", {"name": "text", "chemical_formula": "optional",
                                                                     "physical_form": "optional"}, c,
                           self.add_sample),
            "start_conversion": ("convert the data files of a folder of a project to NeXus (NOMAD action)",
                                 {"upload_id": "ID", "folder": "path", "technique": "id or auto"}, c,
                                 self.start_conversion),
            "publish_project": ("publish a project (cannot be undone)", {"upload_id": "ID",
                                                                         "embargo_months": "0-36"},
                                lambda a: True, self.publish_project),
            "delete_project": ("delete a project with all its files (cannot be undone)", {"upload_id": "ID"},
                               lambda a: True, self.delete_project),
            "nomad_api": ("any call of the NOMAD API v1 (e.g. GET /uploads/<id>/entries)",
                          {"method": "GET|POST|PUT|DELETE", "path": "/...", "body": "JSON (optional)",
                           "params": "query parameters (optional)"},
                          lambda a: str(a.get("method", "GET")).upper() != "GET", self.nomad_api),
        }

    def describe(self):
        return "\n".join(f"- {n}({', '.join(f'{k}: {v}' for k, v in a.items())}): {d}"
                         for n, (d, a, _c, _f) in self.spec.items())

    def _cl(self):
        cl = self.ctx.client()
        if not cl:
            raise ValueError("not connected to NOMAD (tab 1 / tab 4)")
        return cl

    def _users(self, names):
        out, unknown = [], []
        for n in names or []:
            n = str(n).strip()
            if not n:
                continue
            if re.fullmatch(r"[0-9a-f-]{20,}", n):
                out.append(n)
                continue
            hits = self._cl().search_users(n.split()[0] if " " in n and "," not in n else n)
            full = [h for h in hits if (h.get("name") or "").lower() == n.lower()] or \
                   [h for h in hits if n.lower() in (h.get("name") or "").lower()]
            if len(full) == 1:
                out.append(full[0]["user_id"])
            else:
                unknown.append(n)
        return out, unknown

    # the tools
    def whoami(self):
        return self._cl().me()

    def list_techniques(self):
        return [{"id": t.id, "label": t.label, "definitions": t.nxdls} for t in tq.TECHNIQUES.values()]

    def list_projects(self, name_contains=""):
        rows = [{"upload_id": u, "name": n, "published": p} for u, n, p in self._cl().uploads(page_size=200)]
        t = str(name_contains or "").lower()
        return [r for r in rows if t in str(r["name"]).lower()][:100]

    def project_info(self, upload_id):
        d = self._cl()._req("GET", f"/uploads/{upload_id}").get("data") or {}
        return {k: d.get(k) for k in ("upload_id", "upload_name", "main_author", "coauthors", "published",
                                      "entries", "upload_create_time", "process_status")}

    def list_files(self, upload_id, path=""):
        return [{"name": n, "is_file": f, "size": s} for n, f, s in self._cl().listdir(upload_id, path)][:300]

    def search_users(self, prefix):
        return [{k: u.get(k) for k in ("user_id", "name", "affiliation")} for u in self._cl().search_users(prefix)]

    def search_entries(self, text="", kind="other", upload_id=""):
        return [{k: r[k] for k in ("entry_id", "upload_id", "name", "entry_type", "mainfile", "lab_ids")}
                for r in entries.search(self._cl(), text, kind or "other", upload_id=upload_id or "", limit=30)]

    def read_entry(self, entry_id):
        a = entries.archive(self._cl(), f"../uploads/x/archive/{entry_id}#/data") or {}
        return a.get("data") or {"metadata": (a.get("metadata") or {})}

    def create_projects(self, names, coauthors=(), eln_entry=False, technique=""):
        cl = self._cl()
        names = names if isinstance(names, list) else expand_names(str(names))
        users, unknown = self._users(coauthors if isinstance(coauthors, list) else expand_names(str(coauthors or "")))
        out = []
        for n in names:
            uid = cl.create_upload(n)
            row = {"name": n, "upload_id": uid}
            if users:
                try:
                    row["coauthors_added"] = len(cl.add_coauthors(uid, users))
                except Exception as e:  # noqa: BLE001
                    row["coauthors_error"] = str(e)[:150]
            if str(eln_entry).lower() in ("true", "1", "yes"):
                try:
                    row["eln_folder"] = self.ctx.eln_entry(uid, n, technique=technique)
                except Exception as e:  # noqa: BLE001
                    row["eln_error"] = str(e)[:150]
            out.append(row)
        return {"created": out, "unknown_users": unknown}

    def rename_project(self, upload_id, name):
        cl = self._cl()
        cl.wait_idle(upload_id)
        cl._req("POST", f"/uploads/{upload_id}/edit", data=json.dumps({"metadata": {"upload_name": name}}).encode(),
                ctype="application/json")
        return {"upload_id": upload_id, "name": name}

    def add_coauthors(self, upload_id, users):
        ids, unknown = self._users(users if isinstance(users, list) else expand_names(str(users)))
        added = self._cl().add_coauthors(upload_id, ids) if ids else []
        return {"added": added, "unknown": unknown}

    def create_eln_entry(self, upload_id, title, technique="", sample="", description="", status="planned"):
        folder = self.ctx.eln_entry(upload_id, title, technique=technique, sample=sample, description=description,
                                    status=status)
        return {"upload_id": upload_id, "folder": folder}

    def fill_form(self, section, field, value):
        app = self.ctx.app
        if section == "technique":
            if not app.instrument_cards:
                raise ValueError("no instrument in the form: add one first (add_instrument)")
            c = app.instrument_cards[0]
            keys = list(c.tw)
            key = field if field in keys else next((k for k in keys if k.endswith(f"::{field}") or
                                                    k.replace("::", "/") == field), None)
            if not key:
                raise ValueError(f"no field {field!r} of the technique; fields: {', '.join(keys[:40])}")
            d = c.get()
            d["fields"][key] = value
            c.set(d)
        else:
            m = self.ctx.get_meta()
            m.setdefault(section, {})[field] = value
            self.ctx.set_meta(m)
        return {"section": section, "field": field, "value": value}

    def set_technique(self, technique, nxdl=""):
        t, n = self.ctx.set_technique(technique, nxdl)
        return {"technique": t, "nxdl": n}

    def add_instrument(self, technique="generic", nxdl="", **fields):
        i, lab = self.ctx.add_instrument(technique, nxdl, **fields)
        return {"instrument": i + 1, "label": lab}

    def add_sample(self, **fields):
        i, name = self.ctx.add_sample(**fields)
        return {"sample": i + 1, "name": name}

    def start_conversion(self, upload_id, folder, technique="auto"):
        from .ingest import ACTION_ID
        iid = self._cl().start_action(ACTION_ID, {"upload_id": upload_id, "folder": folder,
                                                  "technique": technique or "auto"})
        return {"action_instance_id": iid}

    def publish_project(self, upload_id, embargo_months=0):
        self._cl()._req("POST", f"/uploads/{upload_id}/action/publish", {"embargo_length": int(embargo_months or 0)})
        return {"published": upload_id}

    def delete_project(self, upload_id):
        self._cl()._req("DELETE", f"/uploads/{upload_id}")
        return {"deleted": upload_id}

    def nomad_api(self, method="GET", path="/", body=None, params=None):
        path = "/" + str(path or "").lstrip("/")
        if path.startswith("/api/v1"):
            path = path[len("/api/v1"):]
        data = json.dumps(body).encode() if body not in (None, "", {}) else None
        r = self._cl()._req(str(method or "GET").upper(), path, params or None, data=data,
                            ctype="application/json" if data else None)
        return r

    def run(self, name, args):
        if name not in self.spec:
            raise ValueError(f"unknown tool {name!r}")
        fn = self.spec[name][3]
        return fn(**{k: v for k, v in (args or {}).items() if v is not None})


def _short(o, n=3000):
    s = json.dumps(o, default=str, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + " …(shortened)"


def _parse(text):
    """The JSON object of the model's reply (also inside ``` fences or with text around it)."""
    t = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(t[i:j + 1])
        except json.JSONDecodeError:
            pass
    return {"answer": t}


class Agent:
    """Plan-and-act loop over :class:`Tools` with a chat-completions model."""

    def __init__(self, ctx, llm, log=None):
        self.ctx, self.llm, self.log = ctx, llm, log or (lambda m: None)
        self.tools = Tools(ctx)
        self.messages = []
        self.pending = None
        self.trace = []

    def system(self):
        t, n = self.ctx.technique() if hasattr(self.ctx, "technique") else ("", "")
        return ("You are the agent of the Data Assistant, a dashboard that brings research data of any technique "
                "(electron microscopy, XPS, ARPES, XAS, Raman, ellipsometry, XRD, STM/AFM, atom probe ...) with "
                "their metadata into the repository NOMAD, and keeps ELN entries. You act for the signed-in user "
                "through tools on the NOMAD API; you may do whatever the user's login permits.\n"
                "Reply with exactly ONE JSON object and nothing else: either "
                '{"thought": "<short plan>", "tool": "<name>", "args": {...}} to call a tool, or '
                '{"answer": "<reply to the user>"} when done (or to ask the user something).\n'
                "Rules: one tool per reply; never invent IDs -- look them up; do several steps when the task needs "
                "them; tools that delete, publish, change many projects or call the API with other than GET are "
                "confirmed by the user automatically (just call them); answer in the user's language, briefly.\n"
                f"The dashboard's technique now: {t} ({n}).\nTools:\n" + self.tools.describe())

    def _chat(self):
        hist = self.messages[-24:]
        user = hist[-1]["content"] if hist and hist[-1]["role"] == "user" else "continue"
        return self.llm.chat(self.system(), user, max_tokens=max(getattr(self.llm, "max_tokens", 400), 700),
                             history=hist[:-1] if hist and hist[-1]["role"] == "user" else hist)

    def ask(self, text):
        """The user's request -> [(kind, text)] with kind 'answer' | 'tool' | 'confirm' | 'error'."""
        self.messages.append({"role": "user", "content": str(text)})
        return self._loop()

    def confirm(self, yes):
        if not self.pending:
            return [("answer", "There is nothing to confirm.")]
        name, args = self.pending
        self.pending = None
        if not yes:
            self.messages.append({"role": "user", "content": f"The user declined {name}. Do not do it; say what "
                                                             f"else you can do."})
            return [("tool", f"✖ {name} not done")] + self._loop()
        return self._execute(name, args) + self._loop()

    def _execute(self, name, args):
        try:
            res = self.tools.run(name, args)
            out = f"result of {name}: {_short(res)}"
            note = [("tool", f"✔ {name}({_short(args, 200)})")]
        except Exception as e:  # noqa: BLE001
            out = f"error of {name}: {type(e).__name__}: {str(e)[:400]}"
            note = [("tool", f"✖ {name}: {str(e)[:200]}")]
        self.trace.append((name, args, out[:500]))
        self.messages.append({"role": "user", "content": out})
        return note

    def _loop(self):
        out = []
        for _ in range(MAX_STEPS):
            try:
                reply = self._chat()
            except ea.LLMError as e:
                return out + [("error", str(e))]
            self.messages.append({"role": "assistant", "content": reply})
            d = _parse(reply)
            if "tool" in d:
                name, args = str(d.get("tool")), d.get("args") or {}
                if name not in self.tools.spec:
                    self.messages.append({"role": "user", "content": f"error: there is no tool {name!r}"})
                    continue
                if self.tools.spec[name][2](args):
                    self.pending = (name, args)
                    return out + [("confirm", f"I would now call <b>{html.escape(name)}</b> with "
                                              f"<code>{html.escape(_short(args, 600))}</code>. Shall I?")]
                out += self._execute(name, args)
                continue
            return out + [("answer", str(d.get("answer") or reply))]
        return out + [("answer", "I stopped after many steps; tell me how to go on.")]


# ============================================================================== the dialog
class DataAssistantBot(ea.Assistant):
    """EMingest's dialog with the tasks of the Data Assistant (see the module)."""

    def start(self):
        self.history = []
        self._missing_asked = False
        self._return_to = None
        self.agent = None
        hello = self._bot("Hello! I help you put research data of any technique into NOMAD — with the information "
                          "that makes them findable and understandable later —, create ELN entries and projects, and "
                          "(with the language model) do almost anything in NOMAD for you. You can type a question at "
                          "any time.")
        return [hello] + self._goto("task")

    def _ask(self, step, repeat=False):
        if step == "task":
            msgs = super()._ask(step, repeat)
            if msgs:
                msgs[-1]["html"] = msgs[-1]["html"].replace("microscope data", "data")
                msgs[-1]["choices"] = [(lbl.replace("microscope data", "data"), v) for lbl, v in msgs[-1]["choices"]] \
                    + [("🗂 Several new projects", "__projects__"),
                       ("🤖 Anything else (language model)", "__agent__")]
            return msgs
        if step == "p_names":
            return [self._bot("Names of the new projects: one per line or comma-separated; a range such as "
                              "<code>Sample_{1..12}</code> or <code>Run_{A,B,C}</code> is expanded.")]
        if step == "p_coauthors":
            return [self._bot("Who should be co-authors of all of them (NOMAD users; names comma-separated)?",
                              [("Nobody", "__none__")])]
        if step == "p_eln":
            return [self._bot("Shall I also put an ELN entry (a planned measurement, technique "
                              f"<b>{html.escape(tq.get(self.ctx.app.technique).label)}</b>) into each project? "
                              "Data are added to it later (tab 6).", [("✔ Yes", ea.YES), ("No", ea.NO)])]
        if step == "p_confirm":
            p = self._projects
            lst = ", ".join(html.escape(n) for n in p["names"][:20]) + (" …" if len(p["names"]) > 20 else "")
            return [self._bot(f"I will create <b>{len(p['names'])}</b> project(s): {lst}" +
                              (f"; co-authors: {html.escape(', '.join(p['coauthors']))}" if p["coauthors"] else "") +
                              ("; with an ELN entry each" if p["eln"] else "") + ". Go ahead?",
                              [("✔ Create them", ea.YES), ("✎ Change the names", ea.EDIT), ("✖ Cancel", ea.NO)])]
        if step == "agent":
            if not self.llm:
                return [self._bot("For this I need the language model: switch it on under <i>Settings: language "
                                  "model</i> below (and test it). Without it I can create several projects at once "
                                  "or guide you through an upload.",
                                  [("🗂 Several new projects", "__projects__"), ("↩ Back", "__back__")])]
            return [self._bot("Tell me what to do — for example <i>“make the 5 projects of my XPS beamtime and share "
                              "them with Anna Schmidt”</i>, <i>“which of my projects have no NeXus files?”</i> or "
                              "<i>“rename all projects named test* to …”</i>. I show what I do; anything that deletes, "
                              "publishes or changes many projects waits for your yes.", [("↩ Back", "__back__")])]
        if step == "agent_confirm":
            return []
        return super()._ask(step, repeat)

    def say(self, text):
        if self.step in ("agent", "agent_confirm", "p_names", "p_coauthors") and not ea.looks_like_secret(text):
            text = str(text or "").strip()
            if not text:
                return []
            return [self._user(text)] + self._handle(self.step, text, typed=True)
        return super().say(text)

    def _agent_msgs(self, items):
        out = []
        for kind, txt in items:
            if kind == "tool":
                out.append(self._bot(f"<small style='color:#666'>{txt if txt.startswith(('✔', '✖')) else html.escape(txt)}"
                                     f"</small>"))
            elif kind == "confirm":
                self.step = "agent_confirm"
                out.append(self._bot(txt, [("✔ Yes", ea.YES), ("✖ No", ea.NO)]))
            elif kind == "error":
                out.append(self._bot(f"<span style='color:#c62828'>{html.escape(txt)}</span>"))
            else:
                out.append(self._bot(html.escape(txt).replace("\n", "<br>"), [("↩ Back to the start", "__back__")]))
        return out

    def _handle(self, step, value, typed):
        val = value
        if step == "task" and val in ("__projects__", "__agent__"):
            if val == "__projects__":
                self._projects = {"names": [], "coauthors": [], "eln": False}
                return self._goto("p_names")
            return self._goto("agent")
        if step == "task" and typed and re.search(r"(several|many|mehrere|\d+)\s+(new\s+)?(projects|projekte)",
                                                  str(val), re.I):
            self._projects = {"names": [], "coauthors": [], "eln": False}
            return self._goto("p_names")
        if val == "__back__" and step in ("agent", "agent_confirm", "p_names", "p_coauthors", "p_eln", "p_confirm"):
            return self._goto("task")
        if step == "p_names":
            names = expand_names(val)
            if not names:
                return [self._bot("I did not find any names.")] + self._ask(step)
            self._projects["names"] = names
            return self._goto("p_coauthors")
        if step == "p_coauthors":
            self._projects["coauthors"] = [] if val == "__none__" or re.fullmatch(r"(no|none|nobody|keine?n?)\.?",
                                                                                  str(val).strip(), re.I) \
                else expand_names(val)
            return self._goto("p_eln")
        if step == "p_eln":
            self._projects["eln"] = val == ea.YES or (typed and bool(re.match(r"(y|yes|ja|j)\b", str(val), re.I)))
            return self._goto("p_confirm")
        if step == "p_confirm":
            if val == ea.EDIT:
                return self._goto("p_names")
            if val != ea.YES:
                return [self._bot("Cancelled.")] + self._goto("task")
            return self._create_projects()
        if step == "agent":
            if not self.llm:
                return self._ask("agent")
            if self.agent is None or self.agent.llm is not self.llm:
                self.agent = Agent(self.ctx, self.llm, log=self.log)
            return self._agent_msgs(self.agent.ask(val))
        if step == "agent_confirm":
            yes = val == ea.YES or (typed and bool(re.match(r"(y|yes|ja|j|ok)\b", str(val), re.I)))
            self.step = "agent"
            return self._agent_msgs(self.agent.confirm(yes))
        return super()._handle(step, value, typed)

    def _create_projects(self):
        p = self._projects
        tools = Tools(self.ctx)
        try:
            r = tools.create_projects(p["names"], p["coauthors"], eln_entry=p["eln"])
        except Exception as e:  # noqa: BLE001
            return [self._bot(f"<span style='color:#c62828'>Could not create the projects: {html.escape(str(e))}"
                              f"</span>")] + self._goto("task")
        rows = "".join(f"<tr><td>{html.escape(x['name'])}</td><td><code>{html.escape(str(x['upload_id']))}</code></td>"
                       f"<td>{'ELN entry' if x.get('eln_folder') else html.escape(x.get('eln_error', ''))}</td></tr>"
                       for x in r["created"])
        msg = f"Created {len(r['created'])} project(s):<table style='font-size:12px'>{rows}</table>"
        if r["unknown_users"]:
            msg += ("<br>Not found as NOMAD users (not added): " + html.escape(", ".join(r["unknown_users"])))
        msg += "<br>Add data to them later: choose the project in tab 4, then tab 6 (overview)."
        try:
            self.ctx.app._list_uploads()
        except Exception:  # noqa: BLE001
            pass
        return [self._bot(msg)] + self._goto("task")
