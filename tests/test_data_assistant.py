"""Tests of the Data Assistant: techniques, form and ELN file, conversions (plugin readers and the
MultiFormatReader), app (technique detection, ELN functions, ELN entries without data, adding data later), the
chatbot (several projects, the agent with a scripted model) and the conversion action (local backend)."""
import json
import os
import shutil
import time

import h5py
import pytest
import yaml

from data_assistant import convert as C
from data_assistant import eln as deln
from data_assistant import loaders, nexus
from data_assistant import profile as P
from data_assistant import techniques as T

DATA = os.path.join(os.path.dirname(__file__), "data")


def d(name):
    return os.path.join(DATA, name)


def meta_for(p, title="test"):
    m = p.empty()
    m["entry"].update(experiment_alias=title, start_time="2026-12-01 10:00")
    m["sample"].update(name="My sample", chemical_formula="SiO2")
    m["users"] = [{"name": "Jane Doe", "orcid": "0000-0002-1825-0097", "affiliation": "HU Berlin"}]
    m["instrument"].update(vendor="ACME", model="M1")
    return m


# ------------------------------------------------------------------------------------------- techniques
@pytest.mark.parametrize("name,tech", [("regular.vms", "xps"), ("Si-wafer-Raman-Spectrum-1.txt", "raman"),
                                       ("test-data.dat", "ellips"), ("XRD-918-16_10.xrdml", "xrd"),
                                       ("STM_WTip_WSe2-SL445_056.sxm", "spm"), ("synthetic.pos", "apm"),
                                       ("synthetic.rrng", "apm"), ("LaSrCoO3_aey.xy", "xas"),
                                       ("Norm_0057.ibw", "igor"), ("spectrum.csv", "generic")])
def test_detect(name, tech):
    assert T.detect(d(name))[0][0] == tech


def test_all_plugins_have_a_technique():
    readers = {t.reader for t in T.TECHNIQUES.values()}
    assert {"xps", "mpes", "xas", "raman", "ellips", "xrd", "spm", "apm", "igor", "tem", "assistant"} <= readers


def test_expand_names():
    from data_assistant.agent import expand_names
    assert expand_names("Sample_{1..3}, Run_{A,B}\nX") == ["Sample_1", "Sample_2", "Sample_3", "Run_A", "Run_B", "X"]
    assert expand_names("S{01..03}") == ["S01", "S02", "S03"]


# ------------------------------------------------------------------------------------------- form and ELN file
@pytest.mark.parametrize("tech", [t for t in T.TECHNIQUES if t != "em"])
def test_profile_roundtrip(tech):
    p = P.Profile(tech)
    m = meta_for(p)
    if p.tfields:
        f = next((x for x in p.tfields if x["type"] == "str"), None)
        if f:
            m["technique"][f["key"]] = "abc"
    eln = p.eln_data(m)
    assert eln["data_assistant"]["technique"] == tech
    nv = eln["data_assistant"]["nexus"]
    assert any(k.endswith("/title") and v == "test" for k, v in nv.items())
    assert any(("USER[user]" in k or "userID[userid]" in k) and v == "Jane Doe" for k, v in nv.items())
    back = p.from_eln_data(yaml.safe_load(yaml.safe_dump(eln)))
    assert back["entry"]["experiment_alias"] == "test"
    assert back["sample"]["name"] == "My sample"
    if p.tfields and f:
        assert back["technique"][f["key"]] == "abc"


def test_plugin_eln_paths():
    # where the common fields go in the ELN file of the plugins
    e = P.Profile("apm").eln_data(meta_for(P.Profile("apm")))
    assert e["entry"]["start_time"].startswith("2026-12-01") and e["specimen"]["alias"] == "My sample"
    assert e["user"][0]["name"] == "Jane Doe" and e["specimen"]["is_simulation"] is False
    e = P.Profile("spm", "NXafm").eln_data(meta_for(P.Profile("spm", "NXafm")))
    assert e["experiment_technique"] == "AFM" and e["definition"] == "NXafm" and e["User"]["name"] == ["Jane Doe"]
    e = P.Profile("mpes").eln_data(meta_for(P.Profile("mpes")))
    assert e["Sample"]["name"] == "My sample" and e["title"] == "test"
    e = P.Profile("xps").eln_data(meta_for(P.Profile("xps")))
    assert e["user"]["identifierNAME[identifier]"].endswith("0000-0002-1825-0097")
    e = P.Profile("ellips").eln_data(meta_for(P.Profile("ellips")))
    assert e["colnames"][0] == "type" and e["skip"] == 3          # defaults the plugin needs


def test_template_has_no_personal_data():
    for f in os.listdir(T.TEMPLATES):
        if f.endswith(".yaml"):
            txt = open(os.path.join(T.TEMPLATES, f), encoding="utf-8").read()
            assert "@" not in txt.replace("/@", "").replace("@type", "").replace("@version", "").replace("@url", "") \
                .replace("@URL", ""), f


def test_nexus_find_base_class_field():
    assert nexus.find("NXraman", ["/entry/user/name"]) == "/ENTRY[entry]/USER[user]/name"
    assert nexus.clean("/ENTRY[entry]/SAMPLE[sample]/name") == "/entry/sample/name"


def test_loaders():
    s = loaders.read_table(d("spectrum.csv"))
    assert s[0]["name"] == "intensity" and s[0]["units"] == "counts" and s[0]["axes"][0]["units"] == "eV"
    assert len(s[0]["data"]) == 200
    s = loaders.read_table(d("test-data.dat"))            # text column 'E' left out
    assert s[0]["data"].size > 100
    s = loaders.read_pos(d("synthetic.pos"))
    assert s[0]["name"] == "mass_to_charge" and s[0]["data"].size == 5000


# ------------------------------------------------------------------------------------------- conversions
CASES = [("xps", "NXxps", ["regular.vms"], "plugin"), ("raman", "NXraman", ["Si-wafer-Raman-Spectrum-1.txt"], None),
         ("ellips", "NXellipsometry", ["test-data.dat"], "plugin"), ("xrd", "NXxrd_pan", ["XRD-918-16_10.xrdml"],
                                                                     "plugin"),
         ("spm", "NXstm", ["STM_WTip_WSe2-SL445_056.sxm"], "plugin"), ("xas", "NXxas", ["LaSrCoO3_aey.xy"], "plugin"),
         ("igor", "NXmpes", ["Norm_0057.ibw"], "plugin"), ("apm", "NXapm", ["synthetic.pos", "synthetic.rrng"],
                                                            "plugin"),
         ("generic", "NXsensor_scan", ["spectrum.csv"], "plugin")]


@pytest.mark.parametrize("tech,nxdl,files,route", CASES)
def test_convert(tech, nxdl, files, route, tmp_path):
    p = P.Profile(tech, nxdl)
    m = meta_for(p, f"test {tech}")
    if tech == "raman":
        m["technique"]["instrument::beam_incident::wavelength"] = "532.1"
    eln = p.write_eln_data(m, str(tmp_path / "x.eln_data.yaml"))
    cv = C.Converter(tech, nxdl)
    groups = cv.group_files([d(f) for f in files])
    assert len(groups) == 1
    r = cv.convert_group(groups[0], eln, str(tmp_path / "out.nxs"), isolate=True, timeout=600)
    assert r["status"] == "ok", r["message"] + r["log"][-2000:]
    if route:
        assert r["route"] == route, r.get("fallback_reason")
    with h5py.File(r["output"], "r") as f:
        e = f[list(f)[0]]
        assert e["definition"][()].decode() == nxdl
        users = [k for k in e if e[k].attrs.get("NX_class") in (b"NXuser", "NXuser")]
        assert users, "the users of the form are in the file"


def test_fallback_when_the_plugin_fails(tmp_path):
    # raman without the laser wavelength: the WITec parser fails, the MultiFormatReader writes the data
    p = P.Profile("raman")
    eln = p.write_eln_data(meta_for(p), str(tmp_path / "x.eln_data.yaml"))
    r = C.Converter("raman").convert_group([d("Si-wafer-Raman-Spectrum-1.txt")], eln, str(tmp_path / "o.nxs"))
    assert r["status"] == "ok" and r["route"] == "fallback" and r["reader"] == "assistant"
    with h5py.File(r["output"], "r") as f:
        assert f["entry/title"][()].decode() == "test"
        assert f["entry"].attrs["default"] in ("data", b"data")


def test_assistant_reader_any_definition(tmp_path):
    p = P.Profile("generic", "NXoptical_spectroscopy")
    eln = p.write_eln_data(meta_for(p), str(tmp_path / "x.eln_data.yaml"))
    r = C.Converter("generic", "NXoptical_spectroscopy").convert_group([d("spectrum.csv")], eln,
                                                                       str(tmp_path / "o.nxs"), isolate=False)
    assert r["status"] == "ok", r["log"][-1500:]
    with h5py.File(r["output"], "r") as f:
        assert f["entry/data/intensity"].shape == (200,)
        assert f["entry/data"].attrs["signal"] in ("intensity", b"intensity")


# ------------------------------------------------------------------------------------------- app
@pytest.fixture
def app(tmp_path):
    from data_assistant.app import DataAssistantApp
    a = DataAssistantApp(work_dir=str(tmp_path / "work"))
    yield a


def _wait(cond, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.1)
    return False


def test_app_detects_technique_and_keeps_values(app):
    app.add_local(d("regular.vms"))
    app.wait_inspected()
    assert _wait(lambda: app.technique == "xps" and any(s == "technique" for (s, _k) in app.mw))
    m = app.get_meta()
    m["entry"]["experiment_alias"] = "kept"
    key = next(k for (s, k) in app.mw if s == "technique")
    m["technique"][key] = "0.25"
    app.set_meta(m)
    app.w_tech.value = "raman"
    assert app.technique == "raman" and app.get_meta()["entry"]["experiment_alias"] == "kept"
    app.w_tech.value = "xps"
    assert app.technique == "xps"


def test_app_eln_entry_without_data_and_links(app):
    app.w_tech.value = "xrd"
    m = app.get_meta()
    m["entry"].update(experiment_alias="planned XRD", start_time="2026-12-24 09:00")
    m["sample"]["name"] = "lamella 3"
    app.set_meta(m)
    app._links = [{"name": "wafer 7", "reference": "../uploads/U9/archive/E1#/data", "role": "parent sample"},
                  {"name": "TEM 2", "reference": "../uploads/U9/archive/E2#/data", "role": "instrument"},
                  {"name": "fit", "reference": "../uploads/U9/archive/E3#/data", "role": "analysis"},
                  {"name": "paper", "reference": "10.1234/xyz", "role": "publication"}]
    app.add_step("mounted", "2026-12-24 08:30", "sample glued on the holder")
    app.w_schema.value = True
    ds = app.prepare(report=True, conversion="none")
    names = [x[1] for x in ds["items"]]
    assert "planned_XRD.archive.yaml" in names and "planned_XRD.instrument.archive.yaml" not in names
    assert app.w_status.value == "planned"
    arch = yaml.safe_load(open(next(x[0] for x in ds["items"] if x[1] == "planned_XRD.archive.yaml")))["data"]
    assert arch["m_def"] == deln.MEASUREMENT and arch["status"] == "planned" and arch["technique"] == "xrd"
    assert arch["instruments"][0]["reference"] == "../uploads/U9/archive/E2#/data"
    assert {x["role"] for x in arch["references"]} == {"analysis", "publication"}
    assert next(x for x in arch["references"] if x["role"] == "publication")["url"] == "10.1234/xyz"
    assert arch["steps"][0]["name"] == "mounted"
    smp = yaml.safe_load(open(next(x[0] for x in ds["items"] if x[1].endswith(".sample.archive.yaml"))))["data"]
    assert smp["parent_samples"][0]["reference"] == "../uploads/U9/archive/E1#/data"
    wf = yaml.safe_load(open(next(x[0] for x in ds["items"] if x[1].endswith(".provenance.archive.yaml"))))
    tasks = [t["name"] for t in wf["workflow2"]["tasks"]]
    assert tasks[0] == "sample preparation" and tasks[-1].startswith("analysis")
    _check_schema([x[0] for x in ds["items"] if x[1].endswith(".archive.yaml")])


def _check_schema(paths):
    """The archives match the schema of the plugin (NOMAD metainfo)."""
    pytest.importorskip("nomad")
    import data_assistant_nomad.schema_packages.assistant  # noqa: F401
    from nomad.datamodel import EntryArchive
    for p in paths:
        d = yaml.safe_load(open(p))
        if "data" not in d:
            continue
        a = EntryArchive.m_from_dict(d)
        assert a.data is not None and type(a.data).__name__.startswith("DataAssistant"), p


def test_app_add_data_later(app, tmp_path):
    app.w_tech.value = "generic"
    m = app.get_meta()
    m["entry"].update(experiment_alias="later", start_time="2026-12-24 09:00")
    app.set_meta(m)
    app.w_schema.value = True
    ds = app.prepare(report=True, conversion="none")
    arch = yaml.safe_load(open(next(x[0] for x in ds["items"] if x[1] == "later.archive.yaml")))
    # later: the entry is loaded (as by tab 6) and a data file is added and converted here
    app._ingest.previous = arch
    app.add_local(d("spectrum.csv"))
    app.wait_inspected()
    app.w_folder.value, app.w_name.value = ds["folder"], "later"
    ds2 = app.prepare(report=True, conversion="local")
    a2 = yaml.safe_load(open(next(x[0] for x in ds2["items"] if x[1] == "later.archive.yaml")))["data"]
    assert ds2["folder"] == ds["folder"]
    assert [x["name"] for x in a2["data_files"]] == ["spectrum.csv"] and a2["nexus_files"]
    assert ds2["results"][0]["status"] == "ok"


def test_app_overview_and_load_entry(app, tmp_path):
    from mocks import TOKEN, MockNomad
    mock = MockNomad()
    arch = {"data": {"m_def": deln.MEASUREMENT, "name": "planned run", "technique": "raman", "definition": "NXraman",
                     "status": "planned", "datetime": "2026-12-20T10:00:00+01:00", "tags": ["beamtime"],
                     "eln_data_file": "raman/run/run.eln_data.yaml",
                     "users": [{"first_name": "Jane", "last_name": "Doe"}]}}
    mock.uploads["U1"]["raman/run/run.archive.yaml"] = yaml.safe_dump(arch).encode()
    p = P.Profile("raman")
    mm = meta_for(p, "planned run")
    mm["technique"]["instrument::beam_incident::wavelength"] = "785"
    mock.uploads["U1"]["raman/run/run.eln_data.yaml"] = yaml.safe_dump(p.eln_data(mm)).encode()
    mock.extra[("POST", "entries/query")] = lambda q, b: (200, {"data": [
        {"entry_id": "E1", "upload_id": "U1", "mainfile": "raman/run/run.archive.yaml", "entry_name": "planned run",
         "entry_type": "DataAssistantMeasurement", "results": {"eln": {"sections": ["DataAssistantMeasurement"],
                                                                        "tags": ["beamtime"]}}}]})
    mock.extra[("POST", "entries/E1/archive/query")] = lambda q, b: (200, {"data": {"archive": arch}})
    app.source.connect(mock.url, TOKEN)
    app._project = lambda: (app.client, "U1")
    rows = app.overview()
    assert rows and rows[0]["status"] == "planned" and rows[0]["technique"] == "raman"
    app.w_ov_status.value = "measured"
    assert "no entries" in app.w_ov_table.value
    app.w_ov_status.value = "planned"
    meta = app.load_entry(0)
    assert app.technique == "raman" and app.w_folder.value == "raman/run" and app.w_name.value == "run"
    assert app.get_meta()["technique"]["instrument::beam_incident::wavelength"] == "785"
    assert meta and app._ingest.previous["data"]["name"] == "planned run"


# ------------------------------------------------------------------------------------------- chatbot
class ScriptedLLM:
    max_tokens = 400

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, system, user, max_tokens=None, history=()):
        self.seen.append(user)
        return self.replies.pop(0)


def _mock_nomad():
    from mocks import MockNomad
    mock = MockNomad()
    mock.extra[("GET", "users")] = lambda q, b: (200, {"data": [{"user_id": "u-anna-0000000000000000000",
                                                                  "name": "Anna Schmidt"}]})
    added = []

    def edit(q, b):
        added.append(json.loads(b))
        return 200, {}
    for uid in ("U2", "U3", "U4", "U5", "U6", "U7", "U8", "U9"):
        mock.extra[("POST", f"uploads/{uid}/edit")] = edit
    return mock, added


def test_chat_several_projects_without_llm(app):
    from mocks import TOKEN
    mock, added = _mock_nomad()
    app.source.connect(mock.url, TOKEN)
    bot = app.chat
    bot.start()
    bot.choose("__projects__")
    bot.say("XPS_{1..3}")
    bot.say("Anna Schmidt")
    out = bot.choose("__yes__")          # ELN entry in each
    out = bot.choose("__yes__")          # create
    txt = " ".join(m["html"] for m in out)
    assert "Created 3 project(s)" in txt, txt
    assert [mock.names[u] for u in ("U2", "U3", "U4")] == ["XPS_1", "XPS_2", "XPS_3"]
    assert len(added) == 3 and added[0]["metadata"]["coauthors"]["add"] == ["u-anna-0000000000000000000"]
    assert any(k.endswith(".archive.yaml") for k in mock.uploads["U2"])


def test_agent_tools_and_confirmation(app):
    from data_assistant.agent import Agent
    from mocks import TOKEN
    mock, _added = _mock_nomad()
    mock.extra[("DELETE", "uploads/U1")] = lambda q, b: (200, {})
    app.source.connect(mock.url, TOKEN)
    llm = ScriptedLLM([
        json.dumps({"tool": "list_projects", "args": {"name_contains": "focal"}}),
        json.dumps({"tool": "delete_project", "args": {"upload_id": "U1"}}),
        json.dumps({"answer": "Deleted the project 'focal series project'."}),
    ])
    ag = Agent(app._chat_context(), llm)
    out = ag.ask("delete my focal series project")
    assert out[0][0] == "tool" and "list_projects" in out[0][1]
    assert out[-1][0] == "confirm" and ag.pending[0] == "delete_project"
    assert "U1" in llm.seen[1]                           # the tool result went back to the model
    out = ag.confirm(True)
    assert out[0][0] == "tool" and out[0][1].startswith("✔ delete_project") and out[-1][0] == "answer"
    assert any(r[0] == "DELETE" for r in mock.requests)


def test_agent_declined_and_bad_json(app):
    from data_assistant.agent import Agent, _parse
    assert _parse('Sure! ```json\n{"tool": "whoami", "args": {}}\n```')["tool"] == "whoami"
    assert _parse("just text") == {"answer": "just text"}
    llm = ScriptedLLM([json.dumps({"tool": "nomad_api", "args": {"method": "POST", "path": "/uploads"}}),
                       json.dumps({"answer": "ok, not done"})])
    ag = Agent(app._chat_context(), llm)
    assert ag.ask("make an upload")[-1][0] == "confirm"
    assert ag.confirm(False)[-1] == ("answer", "ok, not done")


def test_chat_agent_step_needs_llm(app):
    bot = app.chat
    bot.start()
    out = bot.choose("__agent__")
    assert "language model" in out[-1]["html"]


# ------------------------------------------------------------------------------------------- action
def test_action_local_backend(tmp_path):
    pytest.importorskip("temporalio")
    from emingest_nomad.workflows import backend as be

    from data_assistant_nomad.workflows import activities as act
    from data_assistant_nomad.workflows.models import ConversionInput, StagedConversion
    root = tmp_path / "uploads"
    up = root / "U1" / "xps" / "run1"
    (up / "original_data").mkdir(parents=True)
    shutil.copy(d("regular.vms"), up / "original_data" / "regular.vms")
    p = P.Profile("xps")
    p.write_eln_data(meta_for(p, "run 1"), str(up / "run1.eln_data.yaml"))
    m = meta_for(p, "run 1")
    deln.write_eln(str(up), "run1", m, [], p, prefix="xps/run1")
    be.set_backend(be.LocalBackend(str(root), work=str(tmp_path / "work")))
    try:
        data = ConversionInput(upload_id="U1", folder="xps/run1/original_data")
        st = act.stage_conversion(data)
        assert st.technique == "xps" and st.nxdl == "NXxps" and st.eln_entry == "xps/run1/run1.archive.yaml"
        out = act.convert_files([data.model_dump(), st.model_dump()])
        assert out["results"][0]["status"] == "ok", out["results"][0]
        res = act.publish_conversion([data.model_dump(), StagedConversion.model_validate(st.model_dump()).model_dump(),
                                      out])
        assert res.converted == 1 and (up / "regular.nxs").exists()
        a = yaml.safe_load(open(up / "run1.archive.yaml"))["data"]
        assert a["nexus_files"] == ["xps/run1/regular.nxs"] and a["status"] == "measured"
        act.cleanup_conversion(st.work_dir)
    finally:
        be.set_backend(None)


def test_app_nexus_files_are_a_transfer(app, tmp_path):
    # a NeXus file of another definition (XPS) in tab 1: technique and metadata from it, set up as a transfer
    p = P.Profile("xps")
    eln = p.write_eln_data(meta_for(p, "xps run"), str(tmp_path / "x.eln_data.yaml"))
    r = C.Converter("xps").convert_group([d("regular.vms")], eln, str(tmp_path / "regular.nxs"))
    assert r["status"] == "ok"
    app.add_local(r["output"])
    app.wait_inspected()
    assert _wait(lambda: app.technique == "xps")
    assert app.is_transfer
    assert _wait(lambda: app.get_meta()["entry"].get("experiment_alias") == "xps run")


def test_app_em_is_emingest(app, tmp_path):
    from mocks import _nxem
    f = str(tmp_path / "lamella.nxs")
    _nxem(f)
    app.add_local(f)
    app.wait_inspected()
    assert _wait(lambda: app.technique == "em")
    from emingest import metadata as emd
    assert app.md is emd and app.is_transfer
    assert _wait(lambda: app.get_meta()["sample"].get("name") == "STO lamella 12")
