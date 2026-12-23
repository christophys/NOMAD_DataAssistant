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


def test_ontology():
    from data_assistant import ontology as O
    assert O.search("XPS", "technique")[0]["label"] == "X-ray photoelectron spectroscopy (XPS)"
    t = O.lookup("Optical microscopy", "technique")
    assert t["iri"].endswith("chameo#OpticalMicroscopy") and t["source"] == "CHAMEO"
    assert "Optical microscope" in O.labels("instrument")
    assert O.lookup("annealed material state", "material state")["source"] == "MWO"
    assert O.lookup("grain size", "property")["iri"].startswith("https://w3id.org/pmd/co")
    assert O.technique_term("raman")["label"] == "Raman spectroscopy"
    assert O.technique_term("spm", "NXafm")["label"].startswith("Atomic force microscopy")


def test_app_blocks_appear_with_files(app):
    assert not app.sample_cards and not app.instrument_cards            # nothing but the experiment at first
    app.add_local(d("regular.vms"))
    app.wait_inspected()
    assert _wait(lambda: app.instrument_cards and app.technique == "xps" and app.sample_cards and
                 app.instrument_cards[0].get()["files"])
    c = app.instrument_cards[0]
    assert c.get()["files"] == ["regular.vms"] and c.get()["nxdl"] == "NXxps" and len(c.tw) > 20
    assert len(app.sample_cards) == 1
    assert c.get()["method_iri"].endswith("XpsVariableKinetic")
    key = next(iter(c.tw))
    d_ = c.get()
    d_["fields"][key] = "0.25"
    c.set(d_)
    m = app.get_meta()
    m["entry"]["experiment_alias"] = "kept"
    app.set_meta(m)
    app.set_technique("raman")
    assert app.technique == "raman" and app.get_meta()["entry"]["experiment_alias"] == "kept"
    assert app.instrument_cards[0].get()["files"] == ["regular.vms"]


def test_app_two_techniques_converted_with_their_own_metadata(app):
    app.add_local(d("regular.vms"))
    app.add_local(d("spectrum.csv"))
    app.wait_inspected()
    assert _wait(lambda: len(app.instrument_cards) == 2 and all(c.get()["files"] for c in app.instrument_cards))
    by = {c.get()["technique"]: c for c in app.instrument_cards}
    assert set(by) == {"xps", "generic"}
    assert by["generic"].get()["files"] == ["spectrum.csv"]
    m = app.get_meta()
    m["entry"].update(experiment_alias="two", start_time="2026-12-01 10:00")
    m["samples"][0]["name"] = "CoO"
    app.set_meta(m)
    app.w_schema.value = True
    ds = app.prepare(report=True, conversion="local")
    names = [x[1] for x in ds["items"]]
    assert "two.eln_data.yaml" in names and any(n.startswith("two.generic_") and n.endswith(".eln_data.yaml")
                                                 for n in names)
    assert {r["card"] for r in ds["results"] if r["status"] == "ok"} == {0, 1}
    a = yaml.safe_load(open(next(x[0] for x in ds["items"] if x[1] == "two.archive.yaml")))["data"]
    assert [m_["technique"] for m_ in a["methods"]] == [c.get()["technique"] for c in app.instrument_cards]
    assert all(m_.get("nexus_files") for m_ in a["methods"])
    _check_schema([x[0] for x in ds["items"] if x[1].endswith(".archive.yaml")])


def test_app_samples_and_instruments_without_files(app):
    s1 = app.add_sample()
    s2 = app.add_sample()
    d1 = s1.get()
    d1.update(name="wafer 7", chemical_formula="Si", material_state="annealed material state",
              sample_type="Prepared sample")
    s1.set(d1)
    s1.custom.add("grain size", "35", "µm")
    s2.set(dict(s2.get(), name="lamella 3"))
    s2.add_parent("../uploads/U9/archive/E1#/data")
    r = app.add_instrument("raman")
    o = app.add_instrument("custom")
    od = o.get()
    od.update(method="Optical microscopy", instrument_type="Optical microscope", name="Zeiss Axio", sample=1)
    o.set(od)
    o.custom.add("magnification", "50", "x")
    o.custom.add("temperature", "300", "K")
    assert r.get()["sample"] == 0 and o.get()["sample"] == 1
    m = app.get_meta()
    m["entry"].update(experiment_alias="planned", start_time="2026-12-24 09:00")
    app.set_meta(m)
    app._links = [{"name": "fit", "reference": "../uploads/U9/archive/E3#/data", "role": "analysis"},
                  {"name": "paper", "reference": "10.1234/xyz", "role": "publication"}]
    app.add_step("Polishing", "2026-12-24 08:30", "diamond paste 1 µm")
    app.w_schema.value = True
    ds = app.prepare(report=True, conversion="local")
    names = {x[1]: x[0] for x in ds["items"]}
    assert app.w_status.value == "planned" and ds["results"] == []
    for n in ("planned.archive.yaml", "planned.sample.archive.yaml", "planned.sample_2.archive.yaml",
              "planned.instrument.archive.yaml", "planned.instrument_2.archive.yaml", "planned.data_assistant.yaml",
              "planned.provenance.archive.yaml", "planned.eln_data.yaml"):
        assert n in names, (n, sorted(names))
    a = yaml.safe_load(open(names["planned.archive.yaml"]))["data"]
    assert a["status"] == "planned" and len(a["methods"]) == 2 and len(a["samples"]) == 2
    om = a["methods"][1]
    assert om["technique"] == "custom" and om["method_iri"].endswith("chameo#OpticalMicroscopy")
    assert om["sample"].endswith("planned.sample_2.archive.yaml#/data")
    assert {p["name"] for p in om["parameters"]} == {"magnification", "temperature"}
    assert next(p for p in om["parameters"] if p["name"] == "temperature")["iri"].startswith("https://w3id.org/pmd")
    assert next(x for x in a["references"] if x["role"] == "publication")["url"] == "10.1234/xyz"
    assert a["steps"][0]["iri"].endswith("chameo#Polishing")
    s = yaml.safe_load(open(names["planned.sample.archive.yaml"]))["data"]
    assert s["material_state_iri"].startswith("http://purls.helmholtz-metadaten.de/mwo")
    assert s["properties"][0]["name"] == "grain size" and s["properties"][0]["unit"] == "µm"
    s2_ = yaml.safe_load(open(names["planned.sample_2.archive.yaml"]))["data"]
    assert s2_["parent_samples"][0]["reference"] == "../uploads/U9/archive/E1#/data"
    i2 = yaml.safe_load(open(names["planned.instrument_2.archive.yaml"]))["data"]
    assert i2["instrument_type"] == "Optical microscope" and i2["method_iri"].endswith("OpticalMicroscopy")
    assert {x["name"] for x in i2["settings"]} == {"magnification", "temperature"}
    wf = yaml.safe_load(open(names["planned.provenance.archive.yaml"]))["workflow2"]
    tn = [t["name"] for t in wf["tasks"]]
    assert tn[0].startswith("preparation of lamella 3") and tn[-1].startswith("analysis")
    assert sum(1 for t in tn if t.startswith("measurement")) == 2
    _check_schema([v for k, v in names.items() if k.endswith(".archive.yaml")])
    # the whole form comes back from <name>.data_assistant.yaml
    from data_assistant import eln as E
    back = E.meta_from_archive({}, form=yaml.safe_load(open(names["planned.data_assistant.yaml"])))
    assert [i["technique"] for i in back["instruments"]] == ["raman", "custom"]
    assert back["samples"][1]["parents"] and back["instruments"][1]["custom"][0]["name"] == "magnification"


def test_app_legacy_template_makes_blocks(app):
    # metadata of EMingest (a template / eln_data.yaml of EM): one EM instrument and one sample
    from emingest import metadata as emd
    m = emd.empty()
    m["entry"].update(experiment_alias="old", start_time="2026-01-01")
    m["sample"].update(name="STO", chemical_formula="O3SrTi")
    m["instrument"].update(vendor="JEOL", model="ARM200F", voltage_kV="200")
    app.set_meta(app.md.merge(app.get_meta(), m))
    assert [c.get()["technique"] for c in app.instrument_cards] == ["em"]
    assert app.instrument_cards[0].get()["fields"]["voltage_kV"] == "200"
    assert app.sample_cards[0].get()["name"] == "STO"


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
    app.add_instrument("generic")
    m = app.get_meta()
    m["entry"].update(experiment_alias="later", start_time="2026-12-24 09:00")
    app.set_meta(m)
    app.w_schema.value = True
    ds = app.prepare(report=True, conversion="none")
    arch = yaml.safe_load(open(next(x[0] for x in ds["items"] if x[1] == "later.archive.yaml")))
    app._ingest.previous = arch
    app.add_local(d("spectrum.csv"))
    app.wait_inspected()
    assert _wait(lambda: app.instrument_cards[0].get()["files"] == ["spectrum.csv"])
    app.w_folder.value, app.w_name.value = ds["folder"], "later"
    ds2 = app.prepare(report=True, conversion="local")
    a2 = yaml.safe_load(open(next(x[0] for x in ds2["items"] if x[1] == "later.archive.yaml")))["data"]
    assert ds2["folder"] == ds["folder"]
    assert [x["name"] for x in a2["data_files"]] == ["spectrum.csv"] and a2["nexus_files"]
    assert ds2["results"][0]["status"] == "ok"


def test_app_overview_and_load_entry(app, tmp_path):
    from mocks import TOKEN, MockNomad
    mock = MockNomad()
    form = model_meta()
    arch = {"data": {"m_def": deln.MEASUREMENT, "name": "planned run", "technique": "raman", "definition": "NXraman",
                     "status": "planned", "datetime": "2026-12-20T10:00:00+01:00", "tags": ["beamtime"],
                     "form_file": "raman/run/run.data_assistant.yaml",
                     "methods": [{"name": "Raman", "technique": "raman", "definition": "NXraman"}]}}
    mock.uploads["U1"]["raman/run/run.archive.yaml"] = yaml.safe_dump(arch).encode()
    mock.uploads["U1"]["raman/run/run.data_assistant.yaml"] = yaml.safe_dump({"data_assistant_form": form}).encode()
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
    app.load_entry(0)
    assert app.technique == "raman" and app.w_folder.value == "raman/run" and app.w_name.value == "run"
    assert app.instrument_cards[0].get()["fields"]["instrument::beam_incident::wavelength"] == "785"
    assert app.sample_cards[0].get()["name"] == "Si wafer"
    assert app._ingest.previous["data"]["name"] == "planned run"


def model_meta():
    from data_assistant import model as M
    m = M.CompositeProfile().empty()
    m["entry"].update(experiment_alias="planned run", start_time="2026-12-20 10:00")
    m["samples"] = [M.new_sample(name="Si wafer")]
    i = M.new_instrument("raman")
    i["fields"]["instrument::beam_incident::wavelength"] = "785"
    m["instruments"] = [i]
    return M.mirrors(m)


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
    # a NeXus file of another definition (XPS) in tab 1: an XPS instrument, metadata from the file, a transfer
    p = P.Profile("xps")
    eln = p.write_eln_data(meta_for(p, "xps run"), str(tmp_path / "x.eln_data.yaml"))
    r = C.Converter("xps").convert_group([d("regular.vms")], eln, str(tmp_path / "regular.nxs"))
    assert r["status"] == "ok"
    app.add_local(r["output"])
    app.wait_inspected()
    assert _wait(lambda: app.technique == "xps")
    assert app.is_transfer
    assert _wait(lambda: app.get_meta()["entry"].get("experiment_alias") == "xps run")


def test_app_em_files(app, tmp_path):
    from mocks import _nxem
    f = str(tmp_path / "lamella.nxs")
    _nxem(f)
    app.add_local(f)
    app.wait_inspected()
    assert _wait(lambda: app.technique == "em")
    assert app.is_transfer
    assert _wait(lambda: app.sample_cards and app.get_meta()["samples"][0].get("name") == "STO lamella 12")


def test_action_jobs_of_two_instruments(app, tmp_path):
    # the dashboard's data set of two instruments, converted by the action (jobs)
    pytest.importorskip("temporalio")
    from emingest_nomad.workflows import backend as be

    from data_assistant_nomad.workflows import activities as act
    from data_assistant_nomad.workflows.models import ConversionInput
    app.add_local(d("regular.vms"))
    app.add_local(d("spectrum.csv"))
    app.wait_inspected()
    assert _wait(lambda: len(app.instrument_cards) == 2 and all(c.get()["files"] for c in app.instrument_cards))
    m = app.get_meta()
    m["entry"].update(experiment_alias="act", start_time="2026-12-01 10:00")
    app.set_meta(m)
    app.w_schema.value = True
    ds = app.prepare(report=True, conversion="action")
    data = app.ingest.action_input(ds, "U1")
    assert len(data["jobs"]) == 2
    root = tmp_path / "uploads" / "U1"
    for loc, rel in ds["items"]:
        dst = root / ds["folder"] / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(loc, dst)
    be.set_backend(be.LocalBackend(str(tmp_path / "uploads"), work=str(tmp_path / "work")))
    try:
        ci = ConversionInput(**data)
        st = act.stage_conversion(ci)
        assert sorted(j["technique"] for j in st.group_jobs) == ["generic", "xps"]
        out = act.convert_files([ci.model_dump(), st.model_dump()])
        assert all(r["status"] == "ok" for r in out["results"]), out["results"]
        res = act.publish_conversion([ci.model_dump(), st.model_dump(), out])
        assert res.converted == 2
        a = yaml.safe_load(open(root / ds["folder"] / "act.archive.yaml"))["data"]
        assert all(len(x.get("nexus_files") or []) == 1 for x in a["methods"]) and len(a["nexus_files"]) == 2
    finally:
        be.set_backend(None)


def test_agent_adds_blocks(app):
    from data_assistant.agent import Agent
    llm = ScriptedLLM([
        json.dumps({"tool": "add_sample", "args": {"name": "wafer 7", "chemical_formula": "Si"}}),
        json.dumps({"tool": "add_instrument", "args": {"technique": "Optical microscopy", "name": "Axio"}}),
        json.dumps({"tool": "add_instrument", "args": {"technique": "raman"}}),
        json.dumps({"tool": "fill_form", "args": {"section": "entry", "field": "experiment_alias",
                                                  "value": "survey"}}),
        json.dumps({"answer": "done"})])
    out = Agent(app._chat_context(), llm).ask("a wafer, looked at with the optical microscope and Raman")
    assert out[-1] == ("answer", "done")
    m = app.get_meta()
    assert m["samples"][0]["name"] == "wafer 7" and m["entry"]["experiment_alias"] == "survey"
    assert [(i["technique"], i["method"]) for i in m["instruments"]] == [
        ("custom", "Optical microscopy"), ("raman", "Raman spectroscopy")]
