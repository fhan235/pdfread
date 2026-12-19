"""PDF source text, display coordinates and local translation cache."""

import json

from ..paper import unmask_formulas
from ..settings import get_parse
from ..translate import Translator, cached_translations, translation_namespace


def source(p):
    return unmask_formulas(p.text, getattr(p, "formulas", None) or {})


def eligible(p, options):
    if getattr(p, "skip_translation", False):
        return False
    kind = getattr(p, "kind", "body")
    if kind == "figtext":
        return bool(options.get("translate_figtext"))
    if kind == "caption":
        return bool(options.get("translate_caption", True))
    return kind in {"body", "heading", "list", "table"}


def item(p, value="", *, geometry=False):
    dst = unmask_formulas(value, getattr(p, "formulas", None) or {})
    data = dict(
        idx=p.idx,
        kind=p.kind,
        src=source(p),
        dst=dst,
        status="failed" if dst.startswith("[翻译失败]") else "success",
    )
    if geometry:
        data["rects"] = getattr(p, "rects", [])
    return data


def glossary(doc, library):
    if doc.get("fmt", "pdf") != "pdf":
        return {}
    # SQL returns global entries first, paper-specific overrides last.
    return {entry["source"]: entry["target"] for entry in library.terms(doc.get("lib"))}


def translator(doc, cfg, cache, library):
    tr = Translator(cfg, cache)
    terms = glossary(doc, library)
    if terms:
        tr.set_glossary(terms)
    return tr


def reading_data(doc, cfg, cache, library):
    options = get_parse()
    terms = glossary(doc, library)
    texts = [p.text for page in doc["pages"] for p in page if eligible(p, options)]
    if cfg:
        key = translation_namespace(
            cfg, json.dumps(terms, sort_keys=True, ensure_ascii=False) if terms else ""
        )
        hits = cached_translations(cache, key, texts, cfg.max_chars)
    else:
        hits = iter(())
    rows = []
    for page in doc["pages"]:
        items = []
        for p in page:
            needed = eligible(p, options)
            hit = next(hits, "") if needed else ""
            items.append(dict(item(p, hit, geometry=True), needed=needed))
        rows.append(items)
    return {"pages": rows, "doc": doc["id"]}
