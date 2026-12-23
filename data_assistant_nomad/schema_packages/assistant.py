# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""NOMAD schema of the entries written by the Data Assistant -- built on NOMAD's base sections
(https://docs.nomad-lab.eu/explanation/base_sections.html), so that they are found, shown and linked like the
entries of any other plugin:

* ``DataAssistantSample``      a ``CompositeSystem`` (``lab_id``, ``description`` = history and preparation,
  ``datetime`` = preparation date, ``elemental_composition``); ``parent_samples`` are ``CompositeSystemReference``
  (the wafer a lamella was cut from, the batch a powder came from ...).
* ``DataAssistantInstrument``  an ``Instrument`` (``lab_id``) with vendor, model, serial number, location, the
  technique and its ``settings`` (the fields of the technique the dashboard fills in from this entry).
* ``DataAssistantMeasurement`` a ``Measurement``: ``samples`` / ``instruments`` (``CompositeSystemReference`` /
  ``InstrumentReference``), ``steps`` (``ActivityStep``: the protocol, with times, comments and attachments),
  ``results`` (``MeasurementResult``: one per NeXus file), ``references`` (``SectionReference``: related entries
  with their role); technique, NeXus definition, status, users (``Author`` with ORCID and NOMAD account; they
  become the authors of the entry), data files.
* ``DataAssistantConversion``  an ``Analysis``: which data files gave which NeXus file, with which reader.
"""
from nomad.datamodel.data import ArchiveSection, EntryData
from nomad.datamodel.metainfo.annotations import ELNAnnotation, ELNComponentEnum
from nomad.datamodel.metainfo.basesections import (
    ActivityStep,
    Analysis,
    CompositeSystem,
    CompositeSystemReference,
    Instrument,
    Measurement,
    MeasurementResult,
    SectionReference,
)
from nomad.metainfo import MEnum, Quantity, SchemaPackage, Section, SubSection

from emingest_nomad.authors import set_entry_authors
from emingest_nomad.schema_packages.tem import TEMAuthor, TEMDataFile

try:  # nomad-measurements (FAIRmat-NFDI/nomad-measurements)
    from nomad_measurements.general import NOMADMeasurementsCategory
    _CATEGORIES = [NOMADMeasurementsCategory]
except Exception:  # noqa: BLE001
    _CATEGORIES = []

m_package = SchemaPackage(name="data_assistant_nomad")

S = ELNComponentEnum.StringEditQuantity
N = ELNComponentEnum.NumberEditQuantity
B = ELNComponentEnum.BoolEditQuantity
D = ELNComponentEnum.DateTimeEditQuantity
F = ELNComponentEnum.FileEditQuantity
U = ELNComponentEnum.URLEditQuantity
E = ELNComponentEnum.EnumEditQuantity
STATUSES = ["planned", "in progress", "measured", "analysed", "done"]
ROLES = ["sample", "parent sample", "instrument", "measurement", "analysis", "protocol", "publication", "other"]


class DataAssistantSample(CompositeSystem, EntryData):
    """A sample: NOMAD's CompositeSystem with its formula, physical form and parent samples."""
    m_def = Section(label="Sample (Data Assistant)")
    chemical_formula = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    physical_form = Quantity(type=str, description="bulk, single crystal, thin film, multi layer, powder ...",
                             a_eln=ELNAnnotation(component=S))
    is_simulation = Quantity(type=bool, default=False, a_eln=ELNAnnotation(component=B))
    parent_samples = SubSection(section_def=CompositeSystemReference, repeats=True,
                                description="the samples this one was made from (e.g. the wafer of a lamella)")


class DataAssistantParameter(ArchiveSection):
    """A setting of an instrument / a parameter of a measurement (a field of the technique's ELN template)."""
    m_def = Section(label_quantity="name")
    name = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    value = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    unit = Quantity(type=str, a_eln=ELNAnnotation(component=S))


class DataAssistantInstrument(Instrument, EntryData):
    """An instrument: NOMAD's Instrument with vendor, model, technique and saved settings."""
    m_def = Section(label="Instrument (Data Assistant)")
    location = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    vendor = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    model = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    serial_number = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    technique = Quantity(type=str, description="xps, mpes, xas, raman, ellips, xrd, spm, apm, igor, generic, em",
                         a_eln=ELNAnnotation(component=S))
    settings = SubSection(section_def=DataAssistantParameter, repeats=True)


class DataAssistantStep(ActivityStep):
    """A step of the protocol (name, start time and comment of ActivityStep) with its end and attachments."""
    end_time = Quantity(type=str, description="ISO 8601", a_eln=ELNAnnotation(component=S))
    attachments = Quantity(type=str, shape=["*"], a_browser=dict(adaptor="RawFileAdaptor"))


class DataAssistantLink(SectionReference):
    """A related NOMAD entry (SectionReference) and its role; a DOI / URL for entries elsewhere."""
    m_def = Section(label_quantity="name")
    role = Quantity(type=MEnum(*ROLES), a_eln=ELNAnnotation(component=E))
    url = Quantity(type=str, a_eln=ELNAnnotation(component=U))
    note = Quantity(type=str, a_eln=ELNAnnotation(component=S))


class DataAssistantResult(MeasurementResult):
    """A NeXus file of the data set (MeasurementResult)."""
    nexus_file = Quantity(type=str, a_browser=dict(adaptor="RawFileAdaptor"), a_eln=ELNAnnotation(component=F))
    source_file = Quantity(type=str, a_browser=dict(adaptor="RawFileAdaptor"))
    reader = Quantity(type=str, description="the pynxtools reader that wrote the file")
    definition = Quantity(type=str, description="NeXus application definition")


class DataAssistantMeasurement(Measurement, EntryData):
    """A data set of any technique with its metadata (or an ELN entry without data yet)."""
    m_def = Section(categories=_CATEGORIES, label="Data set (Data Assistant)",
                    a_eln=ELNAnnotation(lane_width="700px"))
    technique = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    definition = Quantity(type=str, description="NeXus application definition", a_eln=ELNAnnotation(component=S))
    status = Quantity(type=MEnum(*STATUSES), a_eln=ELNAnnotation(component=E))
    end_time = Quantity(type=str, description="ISO 8601", a_eln=ELNAnnotation(component=S))
    project_name = Quantity(type=str, a_eln=ELNAnnotation(component=S))
    elabftw_entry = Quantity(type=str, a_eln=ELNAnnotation(component=U))
    eln_data_file = Quantity(type=str, description="metadata for the pynxtools reader (eln_data.yaml)",
                             a_browser=dict(adaptor="RawFileAdaptor"), a_eln=ELNAnnotation(component=F))
    nexus_files = Quantity(type=str, shape=["*"], a_browser=dict(adaptor="RawFileAdaptor"))
    users = SubSection(section_def=TEMAuthor, repeats=True)
    data_files = SubSection(section_def=TEMDataFile, repeats=True)
    steps = SubSection(section_def=DataAssistantStep, repeats=True)
    results = SubSection(section_def=DataAssistantResult, repeats=True)
    references = SubSection(section_def=DataAssistantLink, repeats=True)
    technique_parameters = SubSection(section_def=DataAssistantParameter, repeats=True)

    def normalize(self, archive, logger):
        super().normalize(archive, logger)
        if not self.method and self.technique:
            self.method = self.technique
        people = [{"first_name": a.first_name, "last_name": a.last_name, "affiliation": a.affiliation,
                   "user_id": a.user_id()} for a in self.users or []]
        if people:
            set_entry_authors(archive, people, logger=logger)


class DataAssistantConversionRecord(ArchiveSection):
    m_def = Section(label_quantity="name")
    name = Quantity(type=str)
    input_files = Quantity(type=str, shape=["*"], a_browser=dict(adaptor="RawFileAdaptor"))
    nexus_file = Quantity(type=str, a_browser=dict(adaptor="RawFileAdaptor"), a_eln=ELNAnnotation(component=F))
    status = Quantity(type=str)
    message = Quantity(type=str)
    validation_warnings = Quantity(type=int)
    runtime = Quantity(type=float, unit="s")
    reader = Quantity(type=str)
    route = Quantity(type=str, description="plugin (the technique's reader), fallback (the MultiFormatReader of the "
                                           "Data Assistant) or em (EMingest)")
    definition = Quantity(type=str)
    fallback_reason = Quantity(type=str)


class DataAssistantConversion(Analysis, EntryData):
    """Conversion of data files to NeXus with pynxtools (Analysis)."""
    m_def = Section(label="Data -> NeXus (Data Assistant)")
    eln_entry = Quantity(type=DataAssistantMeasurement,
                         a_eln=ELNAnnotation(component=ELNComponentEnum.ReferenceEditQuantity))
    software = Quantity(type=str)
    conversions = SubSection(section_def=DataAssistantConversionRecord, repeats=True)


m_package.__init_metainfo__()
