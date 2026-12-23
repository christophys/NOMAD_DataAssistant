# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Make the term list of the suggestions (data_assistant/ontology/terms.json) from

* CHAMEO, the Characterisation Methodology Domain Ontology of EMMO (CC BY 4.0):
  https://github.com/emmo-repo/domain-characterisation-methodology (chameo-inferred.ttl): characterisation
  techniques, hardware (instruments, detectors, holders ...), samples and procedures;
* the MatWerk ontology MWO of NFDI-MatWerk (CC0 1.0) with the PMD core ontology it imports:
  https://github.com/ISE-FIZKarlsruhe/mwo (mwo-full.ttl): material states, processes, material properties,
  identifiers, devices.

    python tools/make_ontology.py <clone of domain-characterisation-methodology> <clone of mwo>
"""
import json
import os
import re
import sys

import rdflib
from rdflib.namespace import OWL, RDF, RDFS, SKOS

ELUCIDATION = rdflib.URIRef("https://w3id.org/emmo#EMMO_967080e5_2f42_4eb2_a3a9_c58143e835f9")
IAO_DEF = rdflib.URIRef("http://purl.obolibrary.org/obo/IAO_0000115")


def words(name):
    """CamelCase -> words ('RamanSpectroscopy' -> 'Raman spectroscopy'; acronyms kept)."""
    if " " in name or "_" in name:
        return name.replace("_", " ").strip()
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    parts = s.split()
    out = [parts[0]] + [p if p.isupper() and len(p) > 1 else p.lower() for p in parts[1:]]
    return " ".join(out).replace("Xray", "X-ray").replace("xray", "X-ray")


FIX = {"Exafs": "Extended X-ray absorption fine structure (EXAFS)",
       "Nexafs": "Near-edge X-ray absorption fine structure (NEXAFS)",
       "Fib dic": "FIB-DIC residual stress analysis", "Xps variable kinetic": "X-ray photoelectron spectroscopy (XPS)",
       "Brunauer emmett teller method": "Brunauer-Emmett-Teller method (BET)", "Xrd grazing incidence":
       "Grazing incidence X-ray diffraction (GIXRD)", "HPPC": "Hybrid pulse power characterisation (HPPC)",
       "ICI": "Intermittent current interruption (ICI)", "Scanning kelvin probe": "Scanning Kelvin probe",
       "Scanning auger electron microscopy": "Scanning Auger electron microscopy"}


def display(lab, alt):
    """Label with its acronym: 'Transmission electron microscopy (TEM)'."""
    lab = FIX.get(lab, lab)
    if "(" not in lab:
        acr = [a for a in alt if re.fullmatch(r"[A-Z0-9-]{2,8}", a)]
        if acr:
            lab = f"{lab} ({acr[0]})"
    return lab


def short(txt, n=220):
    t = " ".join(str(txt or "").split())
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + " …"


def subclasses(g, root):
    out, st = set(), [root]
    while st:
        x = st.pop()
        for s in g.subjects(RDFS.subClassOf, x):
            if s not in out and isinstance(s, rdflib.URIRef):
                out.add(s)
                st.append(s)
    return out


def label(g, c):
    for p in (SKOS.prefLabel, RDFS.label):
        for o in g.objects(c, p):
            if getattr(o, "language", None) in (None, "en"):
                return str(o)
    return str(c).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def definition(g, c):
    for p in (ELUCIDATION, IAO_DEF, RDFS.comment, SKOS.definition):
        for o in g.objects(c, p):
            return short(o)
    return ""


def chameo(path):
    g = rdflib.Graph()
    g.parse(os.path.join(path, "chameo-inferred.ttl"), format="turtle")
    byname = {label(g, c): c for c in g.subjects(RDF.type, OWL.Class) if isinstance(c, rdflib.URIRef)}
    out = []
    for root, kind in (("CharacterisationTechnique", "technique"), ("CharacterisationHardware", "hardware"),
                       ("Sample", "sample type"), ("CharacterisationProcedure", "procedure")):
        for c in sorted(subclasses(g, byname[root]), key=str):
            parent = next((label(g, p) for p in g.objects(c, RDFS.subClassOf) if isinstance(p, rdflib.URIRef)), "")
            alt = sorted({str(o) for o in g.objects(c, SKOS.altLabel)})
            alt = [a for a in alt if not a.startswith("has")]
            out.append({"label": display(words(label(g, c)), alt), "iri": str(c), "kind": kind, "source": "CHAMEO",
                        "alt": alt, "parent": "" if parent.startswith("EMMO") else words(parent),
                        "definition": definition(g, c)})
    return out


MWO_KINDS = [  # (label of a class of MWO / PMD core, kind of its subclasses (and itself))
    ("material state", "material state"), ("planned process", "process"), ("material property", "property"),
    ("quality", "property"), ("identifier", "identifier"), ("device", "device"), ("material", "material"),
]


def mwo(path):
    g = rdflib.Graph()
    g.parse(os.path.join(path, "mwo-full.ttl"), format="turtle")
    classes = {c for c in g.subjects(RDF.type, OWL.Class) if isinstance(c, rdflib.URIRef)}
    byname = {}
    for c in classes:
        byname.setdefault(label(g, c), c)
    out, seen = [], set()
    for root, kind in MWO_KINDS:
        if root not in byname:
            continue
        for c in [byname[root]] + sorted(subclasses(g, byname[root]), key=str):
            lab = label(g, c)
            if c in seen or lab.startswith("obsolete") or "#" in lab or len(lab) < 3:
                continue
            if not str(c).startswith(("http://purls.helmholtz-metadaten.de/mwo", "https://w3id.org/pmd/co",
                                      "http://purl.obolibrary.org/obo")):
                continue
            seen.add(c)
            out.append({"label": lab, "iri": str(c), "kind": kind, "source": "MWO", "alt": [], "parent": root,
                        "definition": definition(g, c)})
    return out


def main(chameo_dir, mwo_dir, dst):
    terms = chameo(chameo_dir) + mwo(mwo_dir)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        json.dump({"sources": {
            "CHAMEO": {"title": "Characterisation Methodology Domain Ontology (EMMO)", "license": "CC BY 4.0",
                       "url": "https://emmo-repo.github.io/domain-characterisation-methodology/chameo.html"},
            "MWO": {"title": "NFDI-MatWerk ontology (with the PMD core ontology)", "license": "CC0 1.0",
                    "url": "https://nfdi-matwerk.de/solutions/all-solutions/semantics"}},
            "terms": terms}, f, ensure_ascii=False, indent=0)
    print(len(terms), "terms:", {k: sum(1 for t in terms if t["kind"] == k) for k in {t["kind"] for t in terms}})


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else
         os.path.join(here, "..", "data_assistant", "ontology", "terms.json"))
