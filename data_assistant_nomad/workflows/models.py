# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Input (= the form NOMAD shows for the action) and result of the conversion action of the Data Assistant."""
from pydantic import BaseModel, Field


class ConversionInput(BaseModel):
    """Convert data files of a NOMAD upload to NeXus with pynxtools (the reader of the technique, with the
    MultiFormatReader of the Data Assistant as fallback), with the metadata of an eln_data.yaml."""

    upload_id: str = Field(..., description="ID of the NOMAD upload (not published); the results are written into it")
    user_id: str = Field("", description="set by NOMAD to the user who starts the action")
    folder: str = Field("", description="folder of the upload with the data files; default: the upload root")
    files: list[str] = Field(default_factory=list, description="data files to convert (paths in the upload); "
                                                               "default: all files of the folder the technique reads")
    technique: str = Field("auto", description="em, xps, mpes, xas, raman, ellips, xrd, spm, apm, igor, generic; "
                                               "auto: from the eln_data.yaml, else from the files")
    nxdl: str = Field("", description="NeXus application definition (default: that of the eln_data.yaml / the "
                                      "technique)")
    config: str = Field("", description="config file of the MultiFormatReader (path in the upload); default: the "
                                        "technique's default")
    eln_data: str = Field("", description="metadata (path of a *eln_data.yaml in the upload); default: the one in "
                                          "the folder")
    eln_entry: str = Field("", description="ELN entry of the data set (*.archive.yaml); default: the one next to "
                                           "the eln_data.yaml")
    output_folder: str = Field("", description="folder for the NeXus files; default: the folder (its parent if the "
                                               "folder is 'original_data')")
    name: str = Field("", description="base name of the conversion record and workflow")
    jobs: list[dict] = Field(default_factory=list, description="several instruments of a data set: [{files, "
                                                               "technique, nxdl, eln_data, card}] (written by "
                                                               "the dashboard; replaces files / technique / nxdl / "
                                                               "eln_data)")
    max_file_gb: float = Field(20.0, gt=0, description="files (with sidecars) larger than this are not converted")
    timeout_minutes_per_file: float = Field(120.0, gt=0, description="time limit of one conversion")
    timeout_hours: float = Field(24.0, gt=0, le=168, description="maximum run time of all conversions")


class StagedConversion(BaseModel):
    work_dir: str
    technique: str = "generic"
    nxdl: str = ""
    config_local: str = ""
    groups: list[list[str]] = Field(default_factory=list)
    group_jobs: list[dict] = Field(default_factory=list)      # per group: technique, nxdl, eln_local, card
    local: dict = Field(default_factory=dict)
    eln_data: str = ""
    eln_data_local: str = ""
    eln_entry: str = ""
    data_files: list[str] = Field(default_factory=list)
    output_folder: str = ""
    name: str = ""
    prefix: str = ""


class ConversionResult(BaseModel):
    upload_id: str
    files: list[str] = Field(default_factory=list)
    converted: int = 0
    failed: int = 0
    skipped: int = 0
    details: list[dict] = Field(default_factory=list)
    message: str = ""
