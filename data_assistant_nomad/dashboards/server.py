# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""FastAPI app that NOMAD mounts at ``{api_base_path}/dashboards/data-assistant``: forwards to the Solara server of
the app (a child process, :mod:`emingest_nomad.dashboards.solara_proxy`, shared with the other dashboards)."""
PAGE = "data_assistant_nomad.dashboards.page:Page"


def create_app():
    from fastapi.responses import JSONResponse

    from emingest_nomad.dashboards.solara_proxy import SolaraProcess, proxy_app

    child = SolaraProcess(PAGE, name="data-assistant").start()

    def healthz():
        import data_assistant
        import emingest

        return JSONResponse({"status": "ok" if child.ready(0) else "starting",
                             "data_assistant": data_assistant.__version__, "emingest": emingest.__version__})

    return proxy_app(child, title="Data Assistant", extra_routes={"/healthz": healthz})
