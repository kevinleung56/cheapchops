"""Retailer and manual source adapters."""

from .coles import ColesAdapter
from .manual import ManualAdapter

__all__ = ["ColesAdapter", "ManualAdapter"]
