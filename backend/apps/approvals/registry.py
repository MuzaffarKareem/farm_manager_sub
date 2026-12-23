"""Which model is which document type (INV, PAY, ...). Filled as document apps are built."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import FinancialDocument

_DOCUMENT_TYPES: dict[str, type[FinancialDocument]] = {}


def register[T: type[FinancialDocument]](model: T) -> T:
    """Class decorator: ``@register`` on every concrete document model."""
    if model.doc_type in _DOCUMENT_TYPES:
        raise RuntimeError(f"Document type {model.doc_type} is registered twice")
    _DOCUMENT_TYPES[model.doc_type] = model
    return model


def all_types() -> dict[str, type[FinancialDocument]]:
    return dict(_DOCUMENT_TYPES)


def get_type(doc_type: str) -> type[FinancialDocument] | None:
    return _DOCUMENT_TYPES.get(doc_type)
