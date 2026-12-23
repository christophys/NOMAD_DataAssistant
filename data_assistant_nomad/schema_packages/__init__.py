# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
from nomad.config.models.plugins import SchemaPackageEntryPoint


class DataAssistantSchemaEntryPoint(SchemaPackageEntryPoint):
    def load(self):
        from .assistant import m_package

        return m_package


assistant_schema = DataAssistantSchemaEntryPoint(
    name="Data Assistant ELN",
    description="ELN entries of the Data Assistant on NOMAD's base sections: samples (CompositeSystem, with parent "
                "samples), instruments (Instrument, with their settings), data sets of any technique (Measurement, "
                "with steps, results, links to other entries), and their conversion to NeXus (Analysis).",
)
