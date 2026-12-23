# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Christoph T. Koch
"""Make the ELN templates of the techniques (data_assistant/templates/*.eln.yaml) from the example ELN files of
the pynxtools plugins (Apache-2.0, FAIRmat-NFDI): the structure and the example values are kept (the form shows
the values as examples); names, e-mail addresses, addresses and IDs of persons are removed.

    python tools/make_templates.py <folder with clones of the pynxtools-* repositories>
"""
import os
import sys

import yaml

SOURCES = {
    "xps": "pynxtools-xps/tests/data/vms_regular/eln_data_vms_regular.yaml",
    "xas": "pynxtools-xas/tests/data/specs_xy_aey/eln_data_specs_xy_aey.yaml",
    "raman": "pynxtools-raman/tests/data/witec/eln_data.yaml",
    "ellips": "pynxtools-ellips/tests/data/eln_data.yaml",
    "mpes": "pynxtools-mpes/tests/data/eln_data.yaml",
    "stm": "pynxtools-spm/tests/data/nanonis/stm/v_gen_4_dflt_conf_down/eln_data.yaml",
    "afm": "pynxtools-spm/tests/data/nanonis/afm/v_gen_4_dflt_conf_up/eln_data.yaml",
    "sts": "pynxtools-spm/tests/data/nanonis/sts/v_gen_5e_dflt_conf/eln_data.yaml",
    "apm": "pynxtools-apm/tests/data/default/output.nxs_eln_data.yaml",
}
CONFIGS = {   # config files of the MultiFormatReader that a conversion needs (no default in the plugin)
    "mpes": "pynxtools-mpes/tests/data/config_file.json",
    "igor": "pynxtools-igor/tests/data/config_file.json",
    "apm": "pynxtools-apm/tests/data/default/apm.oasis.specific.yaml",
}
PERSON = {"user", "User", "citeID", "citeid"}


def scrub(d, person=False):
    if isinstance(d, dict):
        return {k: scrub(v, person or k in PERSON) for k, v in d.items()}
    if isinstance(d, list):
        out = [scrub(v, person) for v in d]
        return out[:1] if person else out
    return "" if person else d


def main(src, dst):
    for tech, rel in SOURCES.items():
        with open(os.path.join(src, rel), encoding="utf-8") as f:
            d = yaml.safe_load(f)
        with open(os.path.join(dst, f"{tech}.eln.yaml"), "w", encoding="utf-8") as f:
            f.write(f"# from {rel.split('/')[0]} ({rel}), Apache-2.0, FAIRmat-NFDI; personal data removed\n")
            yaml.safe_dump(scrub(d), f, sort_keys=False, allow_unicode=True)
    for tech, rel in CONFIGS.items():
        with open(os.path.join(src, rel), encoding="utf-8") as f:
            txt = f.read()
        ext = ".oasis.specific.yaml" if rel.endswith(".oasis.specific.yaml") else ".config.json"
        with open(os.path.join(dst, f"{tech}{ext}"), "w", encoding="utf-8") as f:
            f.write(txt)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), "..",
                                                                         "data_assistant", "templates"))
