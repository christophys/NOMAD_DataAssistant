# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""NOMAD action ``data_assistant_nomad.actions:data_assistant_conversion``: converts the data files of a folder of
an upload (or a list of files) of any technique to NeXus with pynxtools -- the reader of the technique's plugin,
with the MultiFormatReader of the Data Assistant as fallback -- using the metadata of the ``*eln_data.yaml`` written
by the dashboard, on a NOMAD CPU worker.  NeXus files, a conversion record and a workflow are added to the upload.

    POST {api}/v1/actions/data_assistant_nomad.actions:data_assistant_conversion/start
    {"data": {"upload_id": "...", "folder": "xps/session_01"}}
"""
from nomad.actions import TaskQueue
from nomad.config.models.plugins import ActionEntryPoint
from pydantic import Field

ACTION_ID = "data_assistant_nomad.actions:data_assistant_conversion"


class DataAssistantActionEntryPoint(ActionEntryPoint):
    task_queue: str = Field(default=TaskQueue.CPU, description="task queue of the worker")

    def load(self):
        from nomad.actions import Action

        from ..workflows.activities import cleanup_conversion, convert_files, publish_conversion, stage_conversion
        from ..workflows.conversion_workflow import DataAssistantConversionWorkflow

        return Action(task_queue=self.task_queue, workflow=DataAssistantConversionWorkflow,
                      activities=[stage_conversion, convert_files, publish_conversion, cleanup_conversion])


data_assistant_conversion = DataAssistantActionEntryPoint(
    name="Data Assistant: convert data to NeXus",
    description="Converts the data files of a folder of an upload -- XPS, MPES/ARPES, XAS, Raman, ellipsometry, "
                "XRD, SPM, atom probe, electron microscopy, Igor Pro and other data -- to NeXus with pynxtools "
                "(the plugin of the technique, the MultiFormatReader of the Data Assistant as fallback), with the "
                "metadata of its eln_data.yaml; NeXus files, a conversion record and a workflow are added.",
)
