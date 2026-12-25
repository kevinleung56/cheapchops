"""Retailer and manual source adapters."""

from .aldi import AldiAdapter
from .coles import ColesAdapter
from .manual import ManualAdapter

__all__ = ["AldiAdapter", "ColesAdapter", "ManualAdapter"]
