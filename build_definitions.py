#!/usr/bin/env python3
"""
Builds the definitions of a language in the language itself, from the Wiktextract
dump of its own Wiktionary (https://kaikki.org/dictionary/rawdata.html). The
packs of build_packs.py come from the English Wiktionary and define in English.

One SQLite file:
  def  - key, word, pos, IPA and the definitions (JSON list)
  form - inflected form -> lemma key, for pages that only name an inflection
  meta - attribution

Usage:
  python3 -I build_definitions.py --raw build/pt-extract.jsonl.gz --lang pt \
      --out build/definitions --version 2026.12.30
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import sqlite3
import unicodedata

APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "＇": "'"})
SKIPPED_POS = {"name", "character", "symbol", "abbrev", "suffix", "prefix", "romanization"}
# "terceira pessoa do singular do presente do indicativo do verbo abater"
INFLECTION = re.compile(
    r"\b(?:pessoa|feminino|plural|particípio|gerúndio|infinitivo|imperativo|flexão|singular)\b.*\b(?:de|do|da)\s+(?:verbo\s+|adjetivo\s+|substantivo\s+)?[\"“']?([\w-]+)[\"”']?\.?$",
    re.IGNORECASE,
)


def key_of(word):
    return " ".join(unicodedata.normalize("NFC", word).translate(APOSTROPHES).lower().split())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True)
    parser.add_argument("--lang", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    name = f"{args.lang}-definitions.db"
    path = os.path.join(args.out, name)
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.executescript(
        """
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE def(id INTEGER PRIMARY KEY, key TEXT NOT NULL, word TEXT NOT NULL, pos TEXT, ipa TEXT, glosses TEXT NOT NULL);
        CREATE TABLE form(key TEXT NOT NULL, lemma TEXT NOT NULL, PRIMARY KEY (key, lemma)) WITHOUT ROWID;
        """
    )
    entries = 0
    for line in gzip.open(args.raw, "rt", encoding="utf-8"):
        record = json.loads(line)
        word = record.get("word")
        if record.get("lang_code") != args.lang or not word or record.get("pos") in SKIPPED_POS:
            continue
        glosses = []
        for sense in record.get("senses", []):
            gloss = " ".join((sense.get("glosses") or [""])[-1].split())
            if not gloss:
                continue
            lemmas = [item["word"] for item in sense.get("form_of", []) if item.get("word")]
            inflection = INFLECTION.search(gloss) if len(gloss) < 160 else None
            if inflection and not lemmas:
                lemmas = [inflection.group(1)]
            if lemmas:
                for lemma in lemmas:
                    if key_of(lemma) != key_of(word):
                        db.execute("INSERT OR IGNORE INTO form VALUES(?,?)", (key_of(word), key_of(lemma)))
            elif gloss not in glosses:
                glosses.append(gloss[:400])
        for form in record.get("forms", []):
            text = form.get("form")
            if text and " " not in text and text != "-" and key_of(text) != key_of(word):
                db.execute("INSERT OR IGNORE INTO form VALUES(?,?)", (key_of(text), key_of(word)))
        if not glosses:
            continue
        ipa = next((sound["ipa"] for sound in record.get("sounds", []) if sound.get("ipa") and "SAMPA" not in sound.get("raw_tags", []) and "X-SAMPA" not in sound.get("raw_tags", [])), None)
        db.execute(
            "INSERT INTO def(key, word, pos, ipa, glosses) VALUES(?,?,?,?,?)",
            (key_of(word), word, record.get("pos"), ipa, json.dumps(glosses[:6], ensure_ascii=False)),
        )
        entries += 1
    db.execute("CREATE INDEX def_key ON def(key)")
    db.executemany("INSERT INTO meta VALUES(?,?)", {
        "lang": args.lang,
        "version": args.version,
        "source": f"{args.lang}.wiktionary.org via Wiktextract (kaikki.org)",
        "license": "CC BY-SA 4.0 / GFDL (Wiktionary contributors)",
    }.items())
    db.commit()
    db.execute("VACUUM")
    db.close()
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    manifest = {"schema": 1, "version": args.version, "packs": [{"lang": args.lang, "file": name, "size": os.path.getsize(path), "sha256": digest, "entries": entries}]}
    with open(os.path.join(args.out, "definitions.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    print(json.dumps(manifest))


if __name__ == "__main__":
    main()
