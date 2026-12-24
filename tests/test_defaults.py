"""Defaults of tab 2: start and end at the time the dashboard was opened; the remembered main author."""
import datetime as dt
import os
import tempfile

D = os.path.join(os.path.dirname(__file__), "data")


def _app(**kw):
    from data_assistant.app import DataAssistantApp
    return DataAssistantApp(work_dir=tempfile.mkdtemp(), server_mode=True, **kw)


def test_launch_time_is_default_and_files_replace_it():
    a = _app()
    m = a.get_meta()
    t0 = dt.datetime.fromisoformat(m["entry"]["start_time"])
    assert abs((dt.datetime.now() - t0).total_seconds()) < 120 and m["entry"]["end_time"] == m["entry"]["start_time"]
    assert "Start" not in a.md.check(m)[0]
    # data of a template / import replace the default ...
    a.set_meta(a.md.merge(a.get_meta(), {"entry": {"start_time": "2026-11-20T10:00:00+01:00"}}))
    m = a.get_meta()
    assert m["entry"]["start_time"].startswith("2026-11-20") and m["entry"]["end_time"] == a.md.soft[("entry", "end_time")]
    # ... but not a value typed by the user
    a.mw[("entry", "end_time")].value = "2026-11-20 16:30"
    a.set_meta(a.md.merge(a.get_meta(), {"entry": {"end_time": "2026-11-21T09:00:00+01:00"}}))
    assert a.get_meta()["entry"]["end_time"] == "2026-11-20 16:30"


def test_chatbot_does_not_take_the_default_as_an_answer():
    a = _app()
    ctx = a._chat_context()
    assert not ctx.get_meta()["entry"]["start_time"]
    m = ctx.get_meta()
    m["entry"]["experiment_alias"] = "x"
    ctx.set_meta(m)                                  # times not answered: the defaults stay
    assert a.get_meta()["entry"]["start_time"] == a.md.soft[("entry", "start_time")]


def test_remembered_main_author_in_tab2():
    from emingest.browserstore import BrowserStore
    a = _app()
    st = a.store if isinstance(a.store, BrowserStore) else None
    assert st is not None
    st._loaded({"new": {"authors": [{"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"}]}})
    assert a.get_meta()["users"][0]["name"] == "Ada Lovelace"
    assert "Ada Lovelace" in a.w_users_note.value
