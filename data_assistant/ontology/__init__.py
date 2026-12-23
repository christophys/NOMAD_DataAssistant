# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Terms of ontologies for the suggestions (autocompletion) of the form, and their IRIs for the ELN entries.

* CHAMEO -- the Characterisation Methodology Domain Ontology of EMMO
  (https://emmo-repo.github.io/domain-characterisation-methodology/chameo.html, CC BY 4.0): characterisation
  techniques, hardware, sample kinds, procedures;
* MWO -- the ontology of NFDI-MatWerk with the PMD core ontology (https://nfdi-matwerk.de/solutions/all-solutions/
  semantics, CC0 1.0): material states, processes, material properties, identifiers, devices;
* a few terms of the Data Assistant itself (instrument kinds derived from the CHAMEO techniques, common parameters,
  units, physical forms), marked ``source: "Data Assistant"`` and linked to the CHAMEO term they derive from.

``terms.json`` is made by ``tools/make_ontology.py`` from the ontology files.
"""
from __future__ import annotations

import functools
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
CHAMEO = "https://w3id.org/emmo/domain/characterisation-methodology/chameo#"

# the techniques of the pynxtools plugins in CHAMEO
TECHNIQUE_IRI = {
    "em": CHAMEO + "TransmissionElectronMicroscopy", "xps": CHAMEO + "XpsVariableKinetic",
    "mpes": CHAMEO + "XpsVariableKinetic", "xas": CHAMEO + "Nexafs", "raman": CHAMEO + "RamanSpectroscopy",
    "ellips": CHAMEO + "Ellipsometry", "xrd": CHAMEO + "XrayDiffraction", "spm": CHAMEO + "ScanningProbeMicroscopy",
    "apm": CHAMEO + "AtomProbeTomography",
}
NXDL_IRI = {"NXstm": CHAMEO + "ScanningTunnelingMicroscopy", "NXsts": CHAMEO + "ScanningTunnelingMicroscopy",
            "NXafm": CHAMEO + "AtomicForceMicroscopy", "NXxas": CHAMEO + "Nexafs"}

PARAMETERS = [  # common parameters of measurements and instruments (custom fields)
    "magnification", "objective", "numerical aperture", "working distance", "field of view", "pixel size",
    "exposure time", "dwell time", "acquisition time", "number of frames", "frame rate", "illumination",
    "wavelength", "laser power", "filter", "polarization", "grating", "slit width", "spectral range", "resolution",
    "accelerating voltage", "beam current", "probe current", "spot size", "detector", "detector gain",
    "temperature", "pressure", "atmosphere", "humidity", "vacuum", "electric field", "magnetic field",
    "voltage", "current", "frequency", "scan speed", "scan size", "step size", "load", "strain rate",
    "sample orientation", "tilt angle", "rotation angle", "calibration standard", "software", "software version",
    "operator", "measurement mode", "number of points", "integration time", "averaging", "count rate",
]
UNITS = ["", "nm", "µm", "mm", "cm", "m", "Å", "pm", "s", "ms", "µs", "ns", "min", "h", "Hz", "kHz", "MHz",
         "eV", "keV", "meV", "V", "kV", "mV", "A", "mA", "µA", "nA", "pA", "W", "mW", "µW", "K", "°C", "Pa",
         "hPa", "mbar", "bar", "Torr", "N", "mN", "µN", "J", "T", "mT", "deg", "rad", "mrad", "%", "counts",
         "counts/s", "1/cm", "g", "mg", "kg", "mol", "mol/l", "g/cm^3", "MPa", "GPa", "s^-1", "pixel", "x"]
PHYSICAL_FORMS = ["bulk", "single crystal", "polycrystal", "thin film", "multilayer", "powder", "foil", "flake",
                  "lamella (TEM)", "needle (APT)", "nanoparticles", "fibre", "liquid", "solution", "gas", "device",
                  "other"]
INSTRUMENT_KINDS = {"microscopy": "microscope", "spectroscopy": "spectrometer", "spectrometry": "spectrometer",
                    "diffraction": "diffractometer", "calorimetry": "calorimeter", "ellipsometry": "ellipsometer",
                    "tomography": "tomograph", "porosimetry": "porosimeter", "dilatometry": "dilatometer",
                    "thermogravimetry": "thermobalance", "testing": "testing machine", "viscometry": "viscometer",
                    "profilometry": "profilometer", "nanoindentation": "nanoindenter", "osmometry": "osmometer",
                    "voltammetry": "potentiostat", "chromatography": "chromatograph"}


@functools.lru_cache(maxsize=1)
def _data():
    with open(os.path.join(HERE, "terms.json"), encoding="utf-8") as f:
        d = json.load(f)
    terms = list(d["terms"])
    tech = [t for t in terms if t["kind"] == "technique"]
    for t in tech:                                    # instrument kinds: 'Raman spectroscopy' -> 'Raman spectrometer'
        base = re.sub(r"\s*\([^)]*\)$", "", t["label"])
        for k, v in INSTRUMENT_KINDS.items():
            if base.lower().endswith(k):
                lab = base[: -len(k)] + v
                terms.append({"label": lab[:1].upper() + lab[1:], "iri": "", "kind": "instrument",
                              "source": "Data Assistant", "alt": [], "parent": t["label"],
                              "definition": f"instrument for {t['label']}", "technique_iri": t["iri"]})
                break
    for p in PARAMETERS:
        terms.append({"label": p, "iri": "", "kind": "parameter", "source": "Data Assistant", "alt": [],
                      "parent": "", "definition": ""})
    return d["sources"], terms


def sources():
    return _data()[0]


def terms(*kinds):
    return [t for t in _data()[1] if not kinds or t["kind"] in kinds]


def labels(*kinds):
    seen, out = set(), []
    for t in terms(*kinds):
        if t["label"].lower() not in seen:
            seen.add(t["label"].lower())
            out.append(t["label"])
    return sorted(out, key=str.lower)


def search(text, *kinds, limit=12):
    """Terms whose label or alternative label matches ``text`` (prefix first, then word prefix, then part)."""
    q = str(text or "").strip().lower()
    if not q:
        return []
    scored = []
    for t in terms(*kinds):
        names = [t["label"]] + list(t.get("alt") or [])
        best = 0
        for n in names:
            n = n.lower()
            if n == q:
                best = max(best, 4)
            elif n.startswith(q):
                best = max(best, 3)
            elif any(w.startswith(q) for w in re.split(r"[\s()/-]+", n)):
                best = max(best, 2)
            elif q in n:
                best = max(best, 1)
        if best:
            scored.append((-best, len(t["label"]), t["label"], t))
    scored.sort(key=lambda x: x[:3])
    return [x[3] for x in scored[:limit]]


def lookup(label, *kinds):
    """The term of exactly this label (or alternative label), or None."""
    q = str(label or "").strip().lower()
    if not q:
        return None
    for t in terms(*kinds):
        if t["label"].lower() == q or q in (a.lower() for a in t.get("alt") or []):
            return t
    return None


def by_iri(iri):
    return next((t for t in _data()[1] if t.get("iri") == iri), None)


def technique_term(technique, nxdl=""):
    return by_iri(NXDL_IRI.get(nxdl) or TECHNIQUE_IRI.get(technique, ""))


def describe(t):
    """One line about a term: source, IRI, definition."""
    if not t:
        return ""
    iri = t.get("iri") or t.get("technique_iri") or ""
    src = t.get("source", "")
    return f"{src}: {t['label']}" + (f" — {t['definition']}" if t.get("definition") else "") + \
        (f" <{iri}>" if iri else "")
