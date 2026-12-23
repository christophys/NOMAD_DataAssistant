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

* **Common fields** (title, times, sample, instrument, users, description, sample history) go wherever the
  technique's reader wants them in its ELN file (`techniques.COMMON` and the overrides of each technique). They
  also go to the matching template paths of the NeXus definition (`techniques.NEXUS`).
* **Fields of the technique** come from the example ELN file of its pynxtools plugin
  (`data_assistant/templates/*.eln.yaml`, made by `tools/make_templates.py`, with personal data removed). The
  required fields of the definition that neither covers are added as well. Levels (required / recommended) are
  those of the definition. The plugin's example values are shown as examples, and the values a reader needs (e.g.
  the column description of ellipsometry files) are filled in.
* The ELN file `<name>.eln_data.yaml` is the one the plugin reads. It has an extra block `data_assistant`: the
  technique, the definition, the form (to load it again) and `nexus` = {template path: value}.

## ELN functions

* **Status** of the entry: planned, in progress, measured, analysed, done.
* **Links to NOMAD entries.** Search the entries you can see by kind (based on NOMAD's base sections), or paste a
  link, a reference or a DOI. Roles: *sample* (used instead of a new sample entry), *parent sample* (e.g. the wafer
  a lamella was cut from), *instrument* (used instead of a new instrument entry), *measurement*, *analysis*,
  *protocol*, *publication*, *other*.
* **Sample entries of their own** (`DataAssistantSample`, a `CompositeSystem` with `parent_samples`) can be reused
  by later data sets. Linking one fills in the sample fields.
* **Instrument entries with their settings** (`DataAssistantInstrument`, an `Instrument` with `settings` = the
  instrument fields of the technique). Linking one fills in the instrument fields and its settings.
* **Protocol:** steps (`ActivityStep`) with time, comment and attached files of tab 1.
* **Workflow:** `<name>.provenance.archive.yaml` is a NOMAD workflow from the parent samples through the sample(s)
  and the measurement (with the instrument) to the NeXus files and the linked analyses. The conversion has its own
  workflow, as in EMingest.
* **ELN entries without data**, e.g. for a planned measurement: upload with no files.
* **Adding data later** (tab 6 · Overview): the ELN entries of the project, with technique, status, tags, date and
  the number of files and NeXus files, can be filtered by status, tag and technique. *Add data to this entry* loads
  an entry's metadata and its folder and name. The files of tab 1 are then added to it and converted with its
  metadata; its earlier files and results are kept.

## The chatbot (tab 5)

It keeps EMingest's guided dialog (upload, transfer, help without a language model) and adds two things:

* **Several new projects at once** (no language model needed). Names can be given one per line, comma-separated or
  as ranges (`Sample_{1..12}`, `Run_{A,B,C}`), with co-authors (NOMAD users). An ELN entry for the planned
  measurement can be added to each project. Data are added to the projects later.
* **The agent** (with the language model). It plans and calls tools on the NOMAD API with your login:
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

Stand-alone: `pip install "nomad-data-assistant[web] @ git+…"`, then in a notebook
`from data_assistant.app import show; show()`.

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
| `data_assistant/app.py` | the app (a subclass of EMingest's) |
| `data_assistant/agent.py` | the chatbot: several projects, the agent and its tools |
| `data_assistant_nomad/` | NOMAD plugin: dashboard, action, schema |
| `tests/` | detection, form round trips, conversions of every technique, app, chatbot and agent (scripted model, mock NOMAD), action |

Run the tests with `pytest tests`.

## License

BSD 3-Clause, see [LICENSE](LICENSE). The ELN templates (`data_assistant/templates`) and part of the test data
(`tests/data`, see its README) come from the pynxtools plugins of FAIRmat-NFDI (Apache-2.0).
