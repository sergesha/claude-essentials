"""Explicit qualified native ontology prompt languages, independent of sources."""

DEFAULT_ONTOLOGY_LANGUAGE = "en"
SUPPORTED_ONTOLOGY_LANGUAGES = frozenset(("en", "zh"))


def validate_ontology_language(value):
    if not isinstance(value, str) or value not in SUPPORTED_ONTOLOGY_LANGUAGES:
        raise ValueError("unsupported ontology_language: expected en or zh")
    return value
