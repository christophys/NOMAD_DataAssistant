# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Solara page of the NOMAD dashboard: the Data Assistant with the user's NOMAD session (as EMingest's page)."""
import shutil

import solara

from data_assistant.app import DataAssistantApp
from emingest.datasource import api_candidates, nomad_token, public_api_url
from emingest_nomad.dashboards.page import connect, session_dir


def make_app(cookies=None, headers=None, root_path=None, work_dir=None):
    app = DataAssistantApp(work_dir=work_dir, server_mode=True, in_nomad=True, cookies=cookies)
    connect(app, nomad_token(cookies), api_candidates(headers, root_path), public_api_url(headers, root_path))
    return app


@solara.component
def Layout(children=[]):  # noqa: B006
    solara.Column(children=children, style={"padding": "4px 8px", "background": "transparent"})


@solara.component
def Page():
    cookies = solara.lab.cookies.value
    headers = solara.lab.headers.value
    from solara.server import settings

    def build():
        wd = session_dir("data_assistant_")
        return make_app(cookies, headers, settings.main.root_path, work_dir=wd), wd

    app, wd = solara.use_memo(build, [])

    def cleanup():
        return lambda: shutil.rmtree(wd, ignore_errors=True)
    solara.use_effect(cleanup, [])
    solara.Title("Data Assistant")
    solara.display(app.ui)
