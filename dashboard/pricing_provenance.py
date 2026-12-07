from __future__ import annotations


def is_untrimmed_source_id(value: object) -> bool:
    return isinstance(value, str) and (not value.strip() or value != value.strip())


def reject_untrimmed_source_ids(values) -> None:
    if any(is_untrimmed_source_id(value) for value in values):
        raise ValueError(
            "Pricing source ids must be trimmed non-empty strings. "
            "Trim the id; scripts/refresh-pricing.py rejects the same ids."
        )
