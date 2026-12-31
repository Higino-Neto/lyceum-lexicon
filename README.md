# Lyceum Lexicon

Dictionary packs for [Lyceum](https://github.com/Higino-Neto/Lyceum), built from the
English Wiktionary through [Wiktextract](https://github.com/tatuylonen/wiktextract)
([kaikki.org](https://kaikki.org/dictionary/rawdata.html) raw dump).

Each pack is one SQLite file per source language. The app downloads it from the
GitHub Release of this repository and opens it read-only, offline.

| Table   | Content |
|---------|---------|
| `entry` | Lemma entries: senses, examples, IPA, audio URLs, etymology, synonyms, antonyms, hypernyms, hyponyms, related and derived terms, inflection table. JSON, raw-deflate compressed in `data`. |
| `form`  | Every inflected or alternative form pointing to its lemma (`courait → courir`, `yeux → œil`). |
| `trans` | Translations of each lemma into every other pack language. English entries carry them directly; the other languages are triangulated through the translation tables of English entries (words listed under the same English sense). `n` counts how many English rows attest a pair and ranks the translations. |
| `meta`  | Pack version, source date, license and statistics. |

Languages: English, Portuguese, Spanish, French, German.

### Definitions

The packs define in English. `build_definitions.py` adds, for readers of the language
itself, definitions from its own Wiktionary (Portuguese for now): `def`, `form` and
`meta` in one SQLite file, published in the `definitions-1` release.

```bash
curl -L -o build/pt-extract.jsonl.gz https://kaikki.org/dictionary/downloads/pt/pt-extract.jsonl.gz
python3 -I build_definitions.py --raw build/pt-extract.jsonl.gz --lang pt \
  --out build/definitions --version 2026.12.30
```

## Build

```bash
curl -L -o build/raw-wiktextract-data.jsonl.gz https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz
python3 -I build_packs.py --raw build/raw-wiktextract-data.jsonl.gz \
  --langs en,pt,es,fr,de --out build/out --version 2026.11.21 --source-date 2026-10-01
./publish.sh 2026.11.21
```

The build streams the dump once (about 10 minutes and 3 GB of input) and needs no
third-party Python packages. Use the per-language files on kaikki.org only for
exploration: they omit most translation tables.

## License

- Pack data: Wiktionary content, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)
  and GFDL, by the Wiktionary contributors. The packs are redistributed under the same terms.
- Build scripts: AGPL-3.0-or-later, like Lyceum.
