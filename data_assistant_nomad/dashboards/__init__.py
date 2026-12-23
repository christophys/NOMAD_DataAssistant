# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""NOMAD dashboard "Data Assistant": data of any technique of pynxtools into NOMAD, with their metadata and ELN
entries.  Served at ``{api_base_path}/dashboards/data-assistant/``; the user's NOMAD login is passed on.

Environment variables of the NOMAD app process: ``DATA_ASSISTANT_DASHBOARD_URL`` (serve the app elsewhere and only
link it), and those of EMingest (``EMINGEST_NOMAD_API``, ``EMINGEST_INTERNAL_API``, ``EMINGEST_ELABFTW_URL``).
"""
import os

from nomad.config.models.plugins import DashboardEntryPoint


class DataAssistantDashboardEntryPoint(DashboardEntryPoint):
    def load(self):
        from .server import create_app

        return create_app()


data_assistant_dashboard = DataAssistantDashboardEntryPoint(
    name="Data Assistant",
    description="Upload data of any technique of pynxtools (XPS, ARPES, XAS, Raman, ellipsometry, XRD, STM/AFM, atom "
                "probe, electron microscopy, Igor Pro and more) with their metadata, or create ELN entries without "
                "data and add data later; link samples, instruments and other entries; conversion to NeXus.",
    id_url_safe="data-assistant",
    launch_modes=["embedded", "tab"],
    external_url=os.environ.get("DATA_ASSISTANT_DASHBOARD_URL") or None,
)
