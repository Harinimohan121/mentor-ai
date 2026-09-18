"""Canonical identity for the strings Gemini writes.

Concept names and misconception descriptions are model output, so the
same idea comes back worded slightly differently between requests.
These two functions are the project's only normalization rules, kept
here so nothing invents a third.

Deterministic formatting only. 'Binary Search' and 'binary  search' are
one concept; 'Binary Search' and 'Binary Search Algorithm' are two.
Recognising those as the same idea needs real semantic matching, which
this deliberately does not attempt.
"""


def normalize_text(text: str) -> str:
    """Lowercase, trim, and collapse runs of whitespace."""
    return " ".join(text.split()).casefold()


def concept_id_for(concept_name: str) -> str:
    """Stable internal identity for a concept's display name.

        'Binary Search'    -> 'binary_search'
        '  Binary  Search' -> 'binary_search'
        'Binary Tree'      -> 'binary_tree'

    Used as the learner model's storage key so a learner's history for
    one concept cannot split across spellings of its name.
    """
    return normalize_text(concept_name).replace(" ", "_")
