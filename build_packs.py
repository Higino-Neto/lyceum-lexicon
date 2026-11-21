#!/usr/bin/env python3
"""
Builds Lyceum dictionary packs from the Wiktextract dump of the English
Wiktionary (https://kaikki.org/dictionary/rawdata.html).

One SQLite file per source language with:
  entry  - lemma entries: senses, examples, IPA, audio, etymology, relations,
           inflected forms (JSON, raw-deflate compressed in `data`)
  form   - every inflected/alternative form -> lemma key (courait -> courir)
  trans  - translations of the lemma into every other pack language. English
           entries carry them directly; other languages are triangulated through
           the translation tables of English entries (same English sense row).
  meta   - pack metadata and attribution

Usage:
  python3 -I build_packs.py --raw build/raw-wiktextract-data.jsonl.gz \
      --langs en,pt,es,fr,de --out build/out --version 2026.11.21
"""
import argparse
import collections
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import time
import unicodedata
import zlib

SCHEMA_VERSION = 1
SENSE_RELATIONS = ("synonyms", "antonyms", "hypernyms", "hyponyms", "coordinate_terms", "related")
ENTRY_RELATIONS = SENSE_RELATIONS + ("derived", "meronyms", "holonyms", "troponyms")
RELATION_LIMIT = 40
SKIP_FORM_TAGS = {"table-tags", "inflection-template", "class", "romanization", "error-unknown-tag"}
APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "＇": "'"})


def key_of(word):
    return " ".join(unicodedata.normalize("NFC", word).translate(APOSTROPHES).lower().split())


def deflate(text):
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(text.encode("utf-8")) + compressor.flush()


def words(items, limit=RELATION_LIMIT):
    out = []
    seen = set()
    for item in items or []:
        word = item.get("word") if isinstance(item, dict) else None
        if word and word not in seen:
            seen.add(word)
            out.append(word)
            if len(out) >= limit:
                break
    return out


def lang_of(translation):
    return translation.get("lang_code") or translation.get("code")


class Pack:
    def __init__(self, lang, path, targets):
        self.lang = lang
        self.targets = targets
        self.path = path
        if os.path.exists(path):
            os.remove(path)
        self.db = sqlite3.connect(path)
        self.db.executescript(
            """
            PRAGMA page_size = 4096;
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE entry(id INTEGER PRIMARY KEY, key TEXT NOT NULL, word TEXT NOT NULL, pos TEXT, data BLOB NOT NULL);
            CREATE TABLE form(key TEXT NOT NULL, lemma TEXT NOT NULL, pos TEXT, tags TEXT);
            CREATE TABLE trans(key TEXT NOT NULL, pos TEXT, lang TEXT NOT NULL, word TEXT NOT NULL, sense TEXT, n INTEGER NOT NULL DEFAULT 1);
            CREATE UNIQUE INDEX trans_unique ON trans(key, pos, lang, word);
            """
        )
        self.stats = collections.Counter()
        self.pending = 0

    def tick(self):
        self.pending += 1
        if self.pending >= 20000:
            self.db.commit()
            self.pending = 0

    def add_entry(self, record):
        word = record["word"]
        pos = record.get("pos")
        senses = []
        form_of_only = True
        form_targets = []
        for sense in record.get("senses", []):
            glosses = sense.get("glosses")
            if not glosses:
                continue
            tags = [tag for tag in sense.get("tags", []) if tag != "form-of"]
            of = words(sense.get("form_of"), 4)
            if of:
                form_targets.append((of, tags))
            else:
                form_of_only = False
            item = {"g": glosses[-1]}
            if tags:
                item["t"] = tags
            topics = sense.get("topics")
            if topics:
                item["tp"] = topics[:4]
            if sense.get("raw_tags"):
                item["rt"] = sense["raw_tags"][:4]
            examples = []
            for example in sense.get("examples", [])[:3]:
                text = example.get("text")
                if not text:
                    continue
                entry = {"x": text}
                translated = example.get("english") or example.get("translation")
                if translated:
                    entry["tr"] = translated
                examples.append(entry)
            if examples:
                item["ex"] = examples
            for relation in SENSE_RELATIONS:
                values = words(sense.get(relation), 20)
                if values:
                    item[relation] = values
            if of:
                item["of"] = of
            senses.append(item)

        if not senses:
            return
        if form_of_only:
            # Pure inflection pages (courait, maisons): keep only the form -> lemma link.
            for targets, tags in form_targets:
                for target in targets:
                    self.add_form(word, target, pos, tags)
            self.stats["form_pages"] += 1
            return

        data = {"s": senses}
        sounds = record.get("sounds", [])
        ipa = list(dict.fromkeys(sound["ipa"] for sound in sounds if sound.get("ipa")))[:4]
        if ipa:
            data["ipa"] = ipa
        audio = []
        for sound in sounds:
            url = sound.get("mp3_url") or sound.get("ogg_url")
            if url:
                audio.append({"u": url, "t": sound.get("tags", [])[:3]})
                if len(audio) >= 3:
                    break
        if audio:
            data["au"] = audio
        if record.get("etymology_text"):
            data["et"] = record["etymology_text"][:1500]
        heads = record.get("head_templates") or []
        if heads and heads[0].get("expansion"):
            data["h"] = heads[0]["expansion"]
        if record.get("tags"):
            data["t"] = record["tags"][:6]
        for relation in ENTRY_RELATIONS:
            values = words(record.get(relation))
            if values:
                data[relation] = values
        forms = []
        for form in record.get("forms", []):
            text = form.get("form")
            tags = form.get("tags", [])
            if not text or text == "-" or SKIP_FORM_TAGS.intersection(tags):
                continue
            forms.append([text, tags[:6]])
            self.add_form(text, word, pos, tags)
        if forms:
            data["fm"] = forms[:60]
        hyphenation = record.get("hyphenations") or []
        if hyphenation and isinstance(hyphenation[0], dict) and hyphenation[0].get("parts"):
            data["hy"] = hyphenation[0]["parts"]

        self.db.execute(
            "INSERT INTO entry(key, word, pos, data) VALUES(?,?,?,?)",
            (key_of(word), word, pos, deflate(json.dumps(data, ensure_ascii=False, separators=(",", ":")))),
        )
        self.stats["entries"] += 1
        self.tick()

        for translation in record.get("translations", []):
            target = lang_of(translation)
            if target in self.targets and target != self.lang and translation.get("word"):
                self.add_translation(word, pos, target, translation["word"], translation.get("sense"))

    def add_form(self, form, lemma, pos, tags):
        form_key = key_of(form)
        lemma_key = key_of(lemma)
        if not form_key or form_key == lemma_key:
            return
        # A click selects one word: "der freie", "am freiesten" can never be looked up.
        if " " in form_key and " " not in lemma_key:
            return
        clean = " ".join(tag for tag in tags if tag not in SKIP_FORM_TAGS and tag != "form-of")
        self.db.execute("INSERT INTO form VALUES(?,?,?,?)", (form_key, lemma_key, pos, clean or None))
        self.stats["forms"] += 1
        self.tick()

    def add_translation(self, word, pos, target, translated, sense):
        # Repeated links (house, home and dwelling all give maison -> casa) rank a translation higher.
        self.db.execute(
            "INSERT INTO trans(key, pos, lang, word, sense) VALUES(?,?,?,?,?) "
            "ON CONFLICT(key, pos, lang, word) DO UPDATE SET n = n + 1",
            (key_of(word), pos or "", target, translated, (sense or "")[:200] or None),
        )
        self.tick()

    def finish(self, version, source_date):
        db = self.db
        db.commit()
        print(f"[{self.lang}] indexing", flush=True)
        db.executescript(
            """
            DELETE FROM form WHERE rowid NOT IN (SELECT MIN(rowid) FROM form GROUP BY key, lemma, pos, tags);
            CREATE INDEX entry_key ON entry(key);
            CREATE INDEX form_key ON form(key);
            DROP INDEX trans_unique;
            CREATE INDEX trans_key ON trans(key, lang, n DESC);
            """
        )
        stats = {
            "entries": db.execute("SELECT COUNT(*) FROM entry").fetchone()[0],
            "forms": db.execute("SELECT COUNT(*) FROM form").fetchone()[0],
            "translations": db.execute("SELECT COUNT(*) FROM trans").fetchone()[0],
            "translatedWords": db.execute("SELECT COUNT(DISTINCT key) FROM trans").fetchone()[0],
            "targets": {
                lang: count for lang, count in db.execute("SELECT lang, COUNT(DISTINCT key) FROM trans GROUP BY lang ORDER BY 2 DESC")
            },
        }
        meta = {
            "schema": str(SCHEMA_VERSION),
            "lang": self.lang,
            "version": version,
            "source": "English Wiktionary via Wiktextract (kaikki.org)",
            "sourceDate": source_date,
            "license": "CC BY-SA 4.0 / GFDL (Wiktionary contributors)",
            "stats": json.dumps(stats),
        }
        db.executemany("INSERT INTO meta VALUES(?,?)", meta.items())
        db.commit()
        db.execute("ANALYZE")
        db.execute("VACUUM")
        db.close()
        return stats


def triangulate(record, packs, pack_langs):
    """English translation table rows link words of different languages by sense."""
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    for translation in record.get("translations", []):
        lang = lang_of(translation)
        word = translation.get("word")
        if lang in pack_langs and word:
            groups[translation.get("sense") or ""][lang].append(word)
    english = record["word"]
    pos = record.get("pos")
    for sense, by_lang in groups.items():
        for source, source_words in by_lang.items():
            pack = packs.get(source)
            if not pack or source == "en":
                continue
            for word in source_words:
                pack.add_translation(word, pos, "en", english, sense)
                for target, target_words in by_lang.items():
                    if target == source:
                        continue
                    for translated in target_words:
                        pack.add_translation(word, pos, target, translated, sense)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True)
    parser.add_argument("--langs", default="en,pt,es,fr,de")
    parser.add_argument("--out", default="build/out")
    parser.add_argument("--version", required=True)
    parser.add_argument("--source-date", default="")
    parser.add_argument("--limit", type=int, default=0, help="stop after N records (testing)")
    args = parser.parse_args()

    langs = [lang.strip() for lang in args.langs.split(",") if lang.strip()]
    os.makedirs(args.out, exist_ok=True)
    pack_langs = set(langs)
    packs = {lang: Pack(lang, os.path.join(args.out, f"{lang}.db"), pack_langs) for lang in langs}

    started = time.time()
    count = 0
    opener = gzip.open if args.raw.endswith(".gz") else open
    with opener(args.raw, "rt", encoding="utf-8") as handle:
        for line in handle:
            count += 1
            if args.limit and count > args.limit:
                break
            if count % 500000 == 0:
                print(f"{count:,} records, {time.time() - started:.0f}s", flush=True)
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            lang = record.get("lang_code")
            if not lang or "word" not in record:
                continue
            pack = packs.get(lang)
            if pack:
                pack.add_entry(record)
            if lang == "en" and record.get("translations"):
                triangulate(record, packs, pack_langs)

    manifest = {"schema": SCHEMA_VERSION, "version": args.version, "sourceDate": args.source_date, "packs": []}
    for lang, pack in packs.items():
        stats = pack.finish(args.version, args.source_date)
        size = os.path.getsize(pack.path)
        manifest["packs"].append({
            "lang": lang,
            "file": os.path.basename(pack.path),
            "size": size,
            "sha256": sha256(pack.path),
            **stats,
        })
        print(f"[{lang}] {size / 1e6:.1f} MB {json.dumps(stats)}", flush=True)
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)
    print(f"done in {time.time() - started:.0f}s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
