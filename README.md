# Data Assistant for NOMAD

The **Data Assistant** brings research data of *any* technique covered by
[pynxtools](https://github.com/FAIRmat-NFDI/pynxtools) and its
[plugins](https://fairmat-nfdi.github.io/pynxtools/reference/plugins.html) into [NOMAD](https://nomad-lab.eu),
with their metadata, and keeps ELN entries for them. It is an extension of
[EMingest](https://github.com/christophys/EMingest): it keeps all of EMingest's functions (data sources, chunked
uploads, metadata form, rich-text description, elabFTW import, chatbot, transfers between Oases, conversion here
or by a NOMAD action) and is no longer specific to electron microscopy.

It is a NOMAD plugin (dashboard **Data Assistant**, the action *Data Assistant: convert data to NeXus*, and an ELN
schema built on NOMAD's base sections). It also runs on its own as a Voilà / Solara app.

## Techniques

| technique | pynxtools reader (plugin) | NeXus definitions | data formats |
|---|---|---|---|
| Electron microscopy | `tem` (EMingest: pynxtools-em + rosettasciio) | NXem | all of rosettasciio and pynxtools-em |
| X-ray photoelectron spectroscopy | `xps` (pynxtools-xps) | NXxps, NXmpes | SPECS .sle/.xml/.xy, Scienta .ibw/.txt, PHI .spe/.pro, VAMAS .vms/.npl, CasaXPS exports |
| Multidimensional photoemission (ARPES …) | `mpes` (pynxtools-mpes) | NXmpes, NXmpes_arpes | HDF5 of the SED / mpes processing |
| X-ray absorption | `xas` (pynxtools-xas) | NXxas and its variants | SPECS .xy, XDI / ESRF / OSCARS HDF5 |
| Raman | `raman` (pynxtools-raman) | NXraman | WITec .txt, Raman Open Database .rod |
| Ellipsometry | `ellips` (pynxtools-ellips) | NXellipsometry | J.A. Woollam .dat |
| X-ray diffraction | `xrd` (pynxtools-xrd) | NXxrd_pan | Panalytical .xrdml, Bruker .brml, Rigaku .rasx |
| Scanning probe microscopy | `spm` (pynxtools-spm) | NXstm, NXafm, NXsts | Nanonis .sxm/.dat, Omicron .sm4, Bruker .spm/.flt/.txt, JPK .jpk |
| Atom probe | `apm` (pynxtools-apm) | NXapm | .pos, .epos, .apt, .ato, .csv, .h5 + .rrng, .rng, .env, .fig.txt |
| Igor Pro data | `igor` (pynxtools-igor) | any (config file) | .ibw, .pxp |
| Any other data | `assistant` (this package) | any definition of pynxtools | tables (.csv, .tsv, .txt, .dat, .xy), images (.tif, .png, .jpg), HDF5, .npy, Igor waves, the formats of rosettasciio |

The technique is detected from the files (tab 1; it can also be chosen, with the definition). Everything follows
it: the fields of the form, the ELN file of the reader, the conversion and the ELN entries.

**MultiFormatReader.** Seven of the plugin readers are
[MultiFormatReaders](https://fairmat-nfdi.github.io/pynxtools/learn/pynxtools/multi-format-reader.html); the Data
Assistant adds one more, `assistant` (`data_assistant.reader.AssistantReader`). It reads any data file that
`data_assistant.loaders` can read, for *any* application definition. Its config dict is built from what was
read: one NXdata group per signal, with axes and units. Its values come from `@data:`, `@attrs:` and `@eln:`, and a
config file of the user can be added on top. A conversion uses the plugin of the technique first. If the plugin
cannot read the file, or writes no data, the `assistant` reader writes the data and the metadata of the form
(*fallback*). Values of the form that a plugin reader does not write go into its NeXus file all the same: the
plugin reader is wrapped by `with_nexus_values`.

## The form (tab 2)

Tab 2 shows only what the data set needs:

* **Always there:** the experiment (title, times, ID, project, tags, status) and its description. Templates and
  earlier data sets are in a closed block at the top.
* **Sample blocks** (*Add sample*). Each has the name, formula, elements and physical form. Its closed *more* part
  has the rest:
  * a link to an existing NOMAD sample entry (used instead of a new one, and it fills the block);
  * IDs, the kind of sample (CHAMEO), the material state (MWO) and the preparation date;
  * the history and the parent samples (e.g. the wafer of a lamella);
  * properties of your own (suggestions from MWO: grain size, density, porosity, CAS number …).
* **Instrument blocks** (*Add instrument*), one per instrument and technique, each with its own NeXus definition:
  * the technique: a pynxtools technique, or a *custom technique*, which is a CHAMEO term (e.g. *Optical
    microscopy*) or free text and can optionally be converted to any definition with the generic reader;
  * name, vendor and model;
  * the data files of tab 1 it measured, and its sample;
  * the fields of the technique, in a closed accordion: from the ELN template of its pynxtools plugin plus the
    required fields of the definition, with levels from the definition;
  * fields of your own (name, value, unit; suggestions of common parameters and MWO properties);
  * a closed part with a link to an existing instrument entry (its saved settings fill the block), the kind of
    instrument, serial number, location and ID.
* **When blocks appear on their own:** files in tab 1 bring an instrument block for each technique recognised in
  them, with the files assigned (and a sample block). A template, an earlier data set or an entry loaded in tab 6
  brings its own samples and instruments.
* **Related NOMAD entries and the protocol** are in closed blocks at the bottom. Protocol steps are suggested from
  CHAMEO procedures and MWO processes.

**Ontologies.** Suggestions while typing come from
[CHAMEO](https://emmo-repo.github.io/domain-characterisation-methodology/chameo.html) (EMMO's characterisation
methodology ontology: 127 techniques, hardware, kinds of samples, procedures) and the
[MatWerk ontology MWO](https://nfdi-matwerk.de/solutions/all-solutions/semantics) with the PMD core ontology
(material states, processes, properties, identifiers). The chosen term's source and definition are shown, and its
IRI is stored in the ELN entries (`method_iri`, `instrument_type_iri`, `sample_type_iri`, `material_state_iri`, and
`iri` of parameters, properties and steps). The pynxtools techniques are mapped to their CHAMEO terms.
`data_assistant/ontology/terms.json` is made by `tools/make_ontology.py`.

**ELN files of the readers.**
* Each converted instrument gets the ELN file its plugin reads: `<name>.eln_data.yaml` for the first,
  `<name>.<technique>_<n>.eln_data.yaml` for the others. The common fields go wherever the plugin wants them, and
  also to the matching template paths of the NeXus definition.
* The whole form is kept in `<name>.data_assistant.yaml`, so it can be loaded again (e.g. to add data later).

## ELN entries (NOMAD base sections)

* **Measurement:** one `DataAssistantMeasurement` (a `Measurement`) per data set, with one `methods` section per
  instrument: technique, definition, CHAMEO term, instrument, sample, data files, eln_data file, NeXus files and
  parameters. It also holds the samples and instruments as references, `steps` (`ActivityStep`), `results`
  (`MeasurementResult`), `references` to other entries (`SectionReference` with role; DOIs as URL), status, tags and
  users.
* **Samples:** `DataAssistantSample` (a `CompositeSystem`) with `parent_samples` (`CompositeSystemReference`),
  properties, kind and material state. These are reused later by linking them.
* **Instruments:** `DataAssistantInstrument` (an `Instrument`) with technique, definition, kind and `settings` (the
  instrument fields and your own fields). These are reused later by linking them.
* **Workflow:** `<name>.provenance.archive.yaml` runs from the parent samples through the samples and one
  measurement per instrument to the NeXus files and the linked analyses.
* **ELN entries without data** (e.g. for a planned measurement): upload with no files.
* **Adding data later** (tab 6 · Overview): the ELN entries of the project, with technique(s), status, tags, date
  and the number of files and NeXus files, can be filtered by status, tag and technique. *Add data to this entry*
  loads an entry's whole form and its folder and name. The new files of tab 1 are assigned to its instruments and
  converted with their metadata; earlier files and results are kept.

**The action** converts the files of several instruments of one data set in one run (input `jobs`), each with its
technique, definition and eln_data file.

## The chatbot (tab 5)

It keeps EMingest's guided dialog (upload, transfer, help without a language model) and adds two things:

* **Several new projects at once** (no language model needed). Names can be given one per line, comma-separated or
  as ranges (`Sample_{1..12}`, `Run_{A,B,C}`), with co-authors (NOMAD users). An ELN entry for the planned
  measurement can be added to each project. Data are added to the projects later.
* **The agent** (with the language model). It plans and calls tools on the NOMAD API with your login, and it can
  add sample and instrument blocks to the form:
  * it searches users and entries, and lists projects and files;
  * it creates, renames and shares projects, and reads entries;
  * it creates ELN entries, fills in the form, chooses the technique and starts conversions;
  * it can make any other call of the NOMAD API (`nomad_api`).

  Anything that deletes, publishes, creates more than five projects or calls the API with other than GET is shown
  first and done only after your *yes*. The agent talks JSON with any OpenAI-compatible chat-completions endpoint
  (no native tool calling needed). Tokens typed into the chat are never kept.

## Install

As a NOMAD plugin (e.g. in a [nomad-distro](https://github.com/FAIRmat-NFDI/nomad-distro-template)):

```toml
dependencies = ["nomad-data-assistant[nomad] @ git+https://github.com/christophys/NOMAD_DataAssistant.git@<commit>"]
```

Entry points:

| entry point | what it is |
|---|---|
| `data_assistant_dashboard` | the dashboard, served at `…/dashboards/data-assistant/` |
| `data_assistant_conversion` | the action (Temporal workflow on the CPU workers) |
| `data_assistant_schema` | the ELN schema |
| `assistant` | the pynxtools reader (MultiFormatReader) |

The NOMAD integration of EMingest (`emingest[nomad]`) is installed with it. Its Solara proxy, NOMAD backend and
author handling are shared.

Stand-alone: clone the repository, `pip install -e ".[web]"`, then `solara run webapp/solara_app.py` (a web app in
your browser), or in a notebook `from data_assistant.app import show; show()`.

User manual: [docs/DataAssistant_manual.pdf](docs/DataAssistant_manual.pdf) (slides: `docs/DataAssistant_manual.pptx`).

Convert from the command line:

```
python -m data_assistant.convert --technique xps --nxdl NXxps --eln x.eln_data.yaml --out x.nxs data.vms
dataconverter --reader assistant --nxdl NXsensor_scan data.csv eln_data.yaml
```

## Repository

| path | what it is |
|---|---|
| `data_assistant/techniques.py` | the techniques: readers, definitions, formats, ELN templates, where the common fields go; detection |
| `data_assistant/nexus.py` | the application definitions: template paths, levels, clean paths |
| `data_assistant/profile.py` | the form and the ELN file of a technique (the metadata functions of EMingest for any technique) |
| `data_assistant/reader.py`, `loaders.py` | the MultiFormatReader `assistant` and its file readers; `with_nexus_values` |
| `data_assistant/convert.py` | conversion: plugin, fallback, EM; child processes |
| `data_assistant/eln.py`, `ingest.py`, `entries.py` | ELN entries (base sections), the data set, NOMAD entries (search, links, overview) |
| `data_assistant/model.py` | the metadata with samples and instruments; its functions for the app of EMingest |
| `data_assistant/cards.py` | the sample and instrument blocks of tab 2 |
| `data_assistant/ontology/` | terms of CHAMEO and MWO for the suggestions, and their IRIs |
| `data_assistant/app.py` | the app (a subclass of EMingest's) |
| `data_assistant/agent.py` | the chatbot: several projects, the agent and its tools |
| `data_assistant_nomad/` | NOMAD plugin: dashboard, action, schema |
| `tests/` | detection, form round trips, conversions of every technique, app, chatbot and agent (scripted model, mock NOMAD), action |

Run the tests with `pytest tests`.

## License

BSD 3-Clause, see [LICENSE](LICENSE). The ELN templates (`data_assistant/templates`) and part of the test data
(`tests/data`, see its README) come from the pynxtools plugins of FAIRmat-NFDI (Apache-2.0). The ontology terms
(`data_assistant/ontology/terms.json`) come from CHAMEO (EMMO, CC BY 4.0) and the MatWerk ontology MWO (CC0 1.0).
