# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""The techniques of the Data Assistant: one per pynxtools reader plugin (and NeXus application definition).

==========  ========================================  ===============  ==============================  ======
technique   discipline                                reader           application definitions          MFR
==========  ========================================  ===============  ==============================  ======
em          electron microscopy (EMingest)            tem (EMingest)   NXem                            no
xps         X-ray photoelectron spectroscopy          xps              NXxps, NXmpes                   yes
mpes        multidimensional photoemission (ARPES)    mpes             NXmpes, NXmpes_arpes            yes
xas         X-ray absorption spectroscopy             xas              NXxas (+ TEY, PFY, ...)         yes
raman       Raman spectroscopy                        raman            NXraman                         yes
ellips      ellipsometry                              ellips           NXellipsometry                  yes
xrd         X-ray diffraction                         xrd              NXxrd_pan                       yes
spm         scanning probe microscopy (STM/AFM/STS)   spm              NXstm, NXafm, NXsts             no
apm         atom probe microscopy                     apm              NXapm                           no
igor        Igor Pro data (waves, experiments)        igor             any (config file)               yes
generic     any other data (tables, images, HDF5)     assistant        any (NXsensor_scan ...)         yes
==========  ========================================  ===============  ==============================  ======

MFR: the reader is a :class:`pynxtools.dataconverter.readers.multi.reader.MultiFormatReader`.  Every conversion
falls back to the MultiFormatReader of this package (reader ``assistant``, :mod:`data_assistant.reader`) when
the plugin cannot read the files, so that a NeXus file with the data and the metadata of the form is always made.

Each technique says where the common fields of the form (title, times, sample, instrument, users) go in the ELN
file that its plugin reads (``common``), which ELN template its form shows (``template``: an example ELN file
of the plugin, ``templates/<template>.eln.yaml``) and which values are filled in by default (``defaults``).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATES = os.path.join(HERE, "templates")

# common field -> path in the ELN file (NeXus-like default; techniques override)
COMMON = {
    "title": "title", "start_time": "start_time", "end_time": "end_time",
    "description": "experiment_description", "experiment_id": "identifier_experiment",
    "sample_name": "sample/name", "sample_id": "sample/identifier", "chemical_formula": "sample/chemical_formula",
    "atom_types": "sample/atom_types", "sample_description": "sample/description",
    "preparation_date": "sample/preparation_date", "physical_form": "sample/physical_form",
    "instrument_name": "instrument/name", "vendor": "instrument/device_information/vendor",
    "model": "instrument/device_information/model", "serial_number": "instrument/device_information/identifier",
    "location": "", "users": "user", "is_simulation": "",
}
# where the common fields go in the NeXus file (cleaned template paths, the first one the definition has)
NEXUS = {
    "title": ["/entry/title"], "start_time": ["/entry/start_time"], "end_time": ["/entry/end_time"],
    "description": ["/entry/experiment_description"], "experiment_id": ["/entry/identifier_experiment",
                                                                        "/entry/experiment_identifier"],
    "sample_name": ["/entry/sample/name", "/entry/sample/sample_name", "/entry/specimen/name", "/entry/sampleid/name"],
    "sample_id": ["/entry/sample/identifier", "/entry/sample/sample_id", "/entry/specimen/identifier",
                  "/entry/sample/identifier_sample"],
    "chemical_formula": ["/entry/sample/chemical_formula", "/entry/specimen/chemical_formula"],
    "atom_types": ["/entry/sample/atom_types", "/entry/specimen/atom_types"],
    "sample_description": ["/entry/sample/description", "/entry/specimen/description"],
    "preparation_date": ["/entry/sample/preparation_date", "/entry/specimen/preparation_date"],
    "physical_form": ["/entry/sample/physical_form"],
    "instrument_name": ["/entry/instrument/name", "/entry/measurement/instrument/name"],
    "vendor": ["/entry/instrument/device_information/vendor", "/entry/instrument/fabrication/vendor",
               "/entry/instrument/hardware/vendor", "/entry/measurement/instrument/fabrication/vendor"],
    "model": ["/entry/instrument/device_information/model", "/entry/instrument/fabrication/model",
              "/entry/instrument/hardware/model", "/entry/measurement/instrument/fabrication/model"],
    "serial_number": ["/entry/instrument/device_information/identifier",
                      "/entry/instrument/fabrication/serial_number", "/entry/instrument/hardware/serial_number"],
    "location": ["/entry/instrument/location"],
    "is_simulation": ["/entry/sample/is_simulation", "/entry/specimen/is_simulation", "/entry/sampleid/is_simulation"],
}
# where they go when the definition does not name them (the groups and fields of the base class NXentry)
NEXUS_DEFAULT = {
    "title": "/ENTRY[entry]/title", "start_time": "/ENTRY[entry]/start_time", "end_time": "/ENTRY[entry]/end_time",
    "description": "/ENTRY[entry]/experiment_description",
    "experiment_id": "/ENTRY[entry]/experiment_identifier", "sample_name": "/ENTRY[entry]/SAMPLE[sample]/name",
    "chemical_formula": "/ENTRY[entry]/SAMPLE[sample]/chemical_formula",
    "sample_description": "/ENTRY[entry]/SAMPLE[sample]/description",
    "preparation_date": "/ENTRY[entry]/SAMPLE[sample]/preparation_date",
    "instrument_name": "/ENTRY[entry]/INSTRUMENT[instrument]/name",
}
USER_DEFAULT = "/ENTRY[entry]/USER[user]"
USER_NEXUS = {"name": "name", "affiliation": "affiliation", "address": "address", "email": "email",
              "orcid": "identifierNAME[identifier_orcid]", "role": "role", "telephone_number": "telephone_number"}
USER_KEYS = {"name": "name", "affiliation": "affiliation", "address": "address", "email": "email",
             "orcid": "orcid", "role": "role"}


@dataclass
class Technique:
    id: str
    label: str
    discipline: str
    reader: str                               # pynxtools reader (entry point name)
    nxdls: list[str]                          # application definitions, the default first
    extensions: tuple[str, ...] = ()          # data files (lower case, with dot; also endings such as _xyz.txt)
    plugin: str = ""                          # Python package of the reader
    templates: dict = field(default_factory=dict)    # nxdl ('' = all) -> ELN template (templates/<x>.eln.yaml)
    config: str = ""                          # default config file of the MultiFormatReader (templates/<x>)
    common: dict = field(default_factory=dict)       # overrides of COMMON
    users: str = "dict"                       # ELN users: list (of dicts) | dict (one user) | columns | none
    user_keys: dict = field(default_factory=dict)    # overrides of USER_KEYS
    defaults: dict = field(default_factory=dict)     # ELN path -> value filled in by default ({nxdl} = the nxdl)
    multi: bool = False                       # several data files give one NeXus file (one group)
    mfr: bool = True                          # the plugin's reader is a MultiFormatReader
    note: str = ""

    def common_path(self, key):
        return self.common.get(key, COMMON.get(key, ""))

    def user_key(self, key):
        return self.user_keys.get(key, USER_KEYS.get(key, key))

    def template_for(self, nxdl):
        t = self.templates.get(nxdl, self.templates.get("", ""))
        return os.path.join(TEMPLATES, f"{t}.eln.yaml") if t else ""

    def config_path(self):
        return os.path.join(TEMPLATES, self.config) if self.config else ""

    @property
    def default_nxdl(self):
        return self.nxdls[0] if self.nxdls else "NXentry"


XAS_NXDLS = ["NXxas", "NXxas_trans", "NXxas_tey", "NXxas_pey", "NXxas_pfy", "NXxas_tfy", "NXxas_herfd"]
APM_EXT = (".apt", ".pos", ".epos", ".ato", ".ops", ".raw", "_trimmed.txt", "_xyz.txt", ".rrng", ".rng", ".env",
           ".fig.txt", ".analysis", ".analysisset", ".str", ".rraw", ".rhit", ".hits", ".root")

TECHNIQUES: dict[str, Technique] = {t.id: t for t in [
    Technique("em", "Electron microscopy (TEM, STEM, SEM, FIB)", "electron microscopy", "tem", ["NXem"],
              plugin="emingest", mfr=False, note="EMingest: all formats of rosettasciio and pynxtools-em"),
    Technique("xps", "X-ray photoelectron spectroscopy (XPS)", "photoemission", "xps", ["NXxps", "NXmpes"],
              (".vms", ".npl", ".sle", ".xml", ".xy", ".ibw", ".txt", ".spe", ".pro", ".csv", ".h5", ".hdf5"),
              plugin="pynxtools_xps", templates={"": "xps"},
              user_keys={"orcid": "identifierNAME[identifier]"},
              common={"sample_name": "sample/name", "sample_description": "sample/description"},
              defaults={"instrument/energy_resolution/type": "calibrated"},
              note="SPECS (.sle, .xml, .xy), Scienta (.ibw, .txt), PHI (.spe, .pro), VAMAS (.vms, .npl), "
                   "CasaXPS exports"),
    Technique("mpes", "Multidimensional photoemission (ARPES, trARPES, momentum microscopy)", "photoemission",
              "mpes", ["NXmpes", "NXmpes_arpes"], (".h5", ".hdf5"), plugin="pynxtools_mpes",
              templates={"": "mpes"}, config="mpes.config.json",
              common={"sample_name": "Sample/name", "preparation_date": "Sample/preparation_date",
                      "sample_description": "Sample/description", "chemical_formula": "Sample/chemical_formula",
                      "atom_types": "Sample/atom_types", "physical_form": "Sample/physical_form",
                      "instrument_name": "Instrument/name", "vendor": "Instrument/device_information/vendor",
                      "model": "Instrument/device_information/model",
                      "serial_number": "Instrument/device_information/identifier", "users": "User"},
              note="binned data of the SED / mpes processing (xarray in HDF5); the default config maps them"),
    Technique("xas", "X-ray absorption spectroscopy (XAS, NEXAFS, EXAFS)", "X-ray spectroscopy", "xas", XAS_NXDLS,
              (".xy", ".h5", ".hdf5"), plugin="pynxtools_xas", templates={"": "xas"},
              note="SPECS Prodigy (.xy), XDI / ESRF / OSCARS HDF5"),
    Technique("raman", "Raman spectroscopy", "optical spectroscopy", "raman", ["NXraman"], (".txt", ".rod"),
              plugin="pynxtools_raman", templates={"": "raman"},
              defaults={"data/unit_x": "nm", "data/unit_y": "counts", "data/longname_x": "Wavelength",
                        "data/longname_y": "Raman Intensity", "data/longname_x_raman": "Raman Shift",
                        "experiment_type": "Raman spectroscopy"},
              note="WITec exports (.txt) and the Raman Open Database (.rod)"),
    Technique("ellips", "Ellipsometry", "optical spectroscopy", "ellips", ["NXellipsometry"], (".dat",),
              plugin="pynxtools_ellips", templates={"": "ellips"},
              defaults={"colnames": ["type", "wavelength", "angle_of_incidence", "Psi", "Delta", "err.Psi",
                                     "err.Delta"], "sep": "\\t", "skip": 3, "experiment_type": "ellipsometry",
                        "Data/data_type": "Psi/Delta", "Data/spectrum_type": "wavelength",
                        "Data/spectrum_unit": "angstrom",
                        "derived_parameter_type": "depolarization", "plot_name": "Psi and Delta"},
              note="J.A. Woollam (.dat): the columns are described by colnames / sep / skip"),
    Technique("xrd", "X-ray diffraction (XRD)", "X-ray diffraction", "xrd", ["NXxrd_pan"],
              (".xrdml", ".brml", ".rasx"), plugin="pynxtools_xrd", users="none",
              note="Malvern Panalytical (.xrdml), Bruker (.brml), Rigaku (.rasx)"),
    Technique("spm", "Scanning probe microscopy (STM, AFM, STS)", "scanning probe microscopy", "spm",
              ["NXstm", "NXafm", "NXsts"], (".sxm", ".sm4", ".spm", ".flt", ".jpk", ".dat", ".txt"),
              plugin="pynxtools_spm", mfr=False,
              templates={"NXstm": "stm", "NXafm": "afm", "NXsts": "sts"}, users="columns",
              common={"sample_name": "Sample/name", "sample_description": "Sample/description",
                      "chemical_formula": "Sample/Sample_component/chemical_formula",
                      "instrument_name": "Instrument/hardware/name", "vendor": "Instrument/hardware/vendor",
                      "model": "Instrument/hardware/model", "serial_number": "", "atom_types": "",
                      "preparation_date": "", "physical_form": "", "users": "User"},
              defaults={"definition": "{nxdl}", "experiment_technique": "{technique}"},
              note="Nanonis (.sxm, .dat), Omicron (.sm4), Bruker (.spm, .flt, .txt), JPK (.jpk)"),
    Technique("apm", "Atom probe microscopy (APT, FIM)", "atom probe microscopy", "apm", ["NXapm"], APM_EXT,
              plugin="pynxtools_apm", mfr=False, multi=True, templates={"": "apm"}, users="list",
              config="apm.oasis.specific.yaml",
              common={"title": "", "start_time": "entry/start_time", "end_time": "entry/end_time",
                      "description": "entry/experiment_description", "experiment_id": "entry/run_number",
                      "sample_name": "specimen/alias", "atom_types": "specimen/atom_types",
                      "chemical_formula": "", "sample_description": "specimen/description",
                      "preparation_date": "specimen/preparation_date", "physical_form": "",
                      "instrument_name": "instrument/instrument_name", "vendor": "instrument/fabrication_vendor",
                      "model": "instrument/fabrication_model",
                      "serial_number": "instrument/fabrication_serial_number", "location": "instrument/location",
                      "is_simulation": "specimen/is_simulation"},
              defaults={"entry/operation_mode": "apt"},
              note="reconstruction (.pos, .epos, .apt, .ato, .csv, .h5) + ranging definitions (.rrng, .rng, "
                   ".env, .fig.txt): one NeXus file per data set"),
    Technique("igor", "Igor Pro data (waves and experiments)", "generic", "igor", ["NXmpes", "NXxps", "NXsensor_scan"],
              (".ibw", ".pxp"), plugin="pynxtools_igor", config="igor.config.json", users="none",
              note="the config file says where the waves go (the default: one wave as NXdata)"),
    Technique("generic", "Other data (tables, images, HDF5, ...)", "generic", "assistant",
              ["NXsensor_scan", "NXoptical_spectroscopy", "NXiv_temp", "NXxrd", "NXscan", "NXtransmission"],
              (".csv", ".tsv", ".txt", ".dat", ".xy", ".tif", ".tiff", ".png", ".jpg", ".jpeg", ".h5",
                           ".hdf5", ".npy", ".ibw"),
              plugin="data_assistant", users="list",
              note="MultiFormatReader of the Data Assistant: the data as NXdata, the metadata of the form"),
]}

SPM_TECHNIQUE = {"NXstm": "STM", "NXafm": "AFM", "NXsts": "STS"}


def get(tid):
    return TECHNIQUES[tid]


def choices():
    return [(t.label, t.id) for t in TECHNIQUES.values()]


# ---------------------------------------------------------------------------------------------- detection
def _head(path, n=4096):
    try:
        with open(path, "rb") as f:
            return f.read(n).decode("latin-1", errors="replace")
    except OSError:
        return ""


def _h5_hint(path):
    try:
        import h5py
        with h5py.File(path, "r") as f:
            keys = []
            f.visit(lambda k: keys.append(k) if len(keys) < 400 else None)
            for k in f:
                g = f[k]
                d = g.get("definition") if isinstance(g, h5py.Group) else None
                if d is not None:
                    v = d[()]
                    return "nexus:" + (v.decode() if hasattr(v, "decode") else str(v))
            s = " ".join(keys).lower()
            attrs = " ".join(str(a).lower() for a in f.attrs)
    except Exception:  # noqa: BLE001
        return ""
    if "binned" in s or ("axes" in s and "data" in s and "metadata" in s):
        return "mpes"
    if any(x in s for x in ("xdi", "mu_trans", "fluo", "energy_enc", "measurement/energy")):
        return "xas"
    if any(x in s for x in ("reconstructiondata", "rangingdata", "atomprobe")):
        return "apm"
    if "xps" in s or "region" in attrs:
        return "xps"
    return ""


def detect(path):
    """Techniques that can read the file, best first: [(technique id, score 0..10, reason)]."""
    from emingest import formats as emf

    n = os.path.basename(path).lower()
    ext = os.path.splitext(n)[1]
    out = []

    def add(t, s, why=""):
        out.append((t, s, why))
    if n.endswith(APM_EXT) or (ext in (".h5", ".hdf5") and "range" in n):
        add("apm", 9, "atom probe file")
    if ext in (".vms", ".npl", ".sle", ".spe", ".pro"):
        add("xps", 10, "XPS format")
    elif ext == ".xml":
        h = _head(path)
        if "SpecsLab" in h or "RegionGroup" in h or "<!DOCTYPE SpecsLab" in h:
            add("xps", 9, "SPECS XML")
    elif ext == ".xy":
        h = _head(path, 20000)
        if "SpecsLab" in h:
            xas = re.search(r"Scan Variable:\s*(Excitation|Photon) Energy", h) or \
                (re.search(r"NEXAFS|Yield", h) and "Binding Energy" not in h)
            add("xas", 8 if xas else 5, "SPECS .xy")
            add("xps", 5 if xas else 8, "SPECS .xy")
    elif ext == ".txt":
        h = _head(path)
        if "[Region" in h or "Number of Regions" in h:
            add("xps", 9, "Scienta export")
        elif re.search(r"UHTS|Excitation Wavelength|Raman", h):
            add("raman", 9, "WITec export")
        elif "\\Version:" in h or "Force file list" in h:
            add("spm", 8, "Bruker SPM text export")
    elif ext == ".rod":
        add("raman", 10, "Raman Open Database")
    elif ext == ".dat":
        h = _head(path)
        if "VASEmethod" in h or re.search(r"^E\t", h, re.M):
            add("ellips", 9, "Woollam ellipsometry")
        elif "Experiment\tbias spectroscopy" in h or "Saved Date" in h:
            add("spm", 9, "Nanonis spectroscopy (STS)")
    elif ext in (".xrdml", ".brml", ".rasx"):
        add("xrd", 10, "XRD format")
    elif ext in (".sxm", ".sm4", ".spm", ".flt", ".jpk"):
        add("spm", 10, "SPM format")
    elif ext == ".ibw":
        h = _head(path, 30000)
        if re.search(r"Pass Energy|Lens Mode|Excitation Energy|Region Name", h):
            add("xps", 8, "Scienta wave")
        add("igor", 6, "Igor wave")
    elif ext == ".pxp":
        add("igor", 8, "Igor experiment")
    elif ext in (".h5", ".hdf5", ".nxs", ".nx", ".nexus"):
        h = _h5_hint(path)
        if h.startswith("nexus:"):
            add("nexus", 10, h[6:])
        elif h:
            add(h, 8, "HDF5 content")
    if not out or max(s for _t, s, _w in out) < 8:
        try:
            if emf.pynxtools_em_accepts(n) or emf.rsciio_plugins_for(n):
                add("em", 7 if ext in (".dm3", ".dm4", ".emd", ".ser", ".emi", ".mrc", ".mib", ".prz", ".blo",
                                       ".tvips", ".nsproj") else 3, "rosettasciio / pynxtools-em")
        except Exception:  # noqa: BLE001
            pass
    if ext in TECHNIQUES["generic"].extensions:
        add("generic", 1 if ext in (".tif", ".tiff") else 4, "table / image / HDF5")
    out.sort(key=lambda x: -x[1])
    seen, res = set(), []
    for t, s, w in out:
        if t not in seen:
            seen.add(t)
            res.append((t, s, w))
    return res


def best(paths):
    """The technique of a data set: the one with the highest summed score of its files ('' if none)."""
    tot = {}
    for p in paths:
        for t, s, _w in detect(p):
            if t != "nexus":
                tot[t] = tot.get(t, 0) + s
    return max(tot, key=tot.get) if tot else ""


def spm_nxdl_for(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".dat":
        return "NXsts"
    if ext in (".spm", ".flt", ".jpk", ".txt"):
        return "NXafm"
    return "NXstm"
