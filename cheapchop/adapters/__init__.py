"""Retailer and manual source adapters."""

from .aldi import AldiAdapter
from .coles import ColesAdapter
from .igashop import IgaShopAdapter
from .manual import ManualAdapter
from .woolworths import WoolworthsAdapter

__all__ = [
    "AldiAdapter",
    "ColesAdapter",
    "IgaShopAdapter",
    "ManualAdapter",
    "WoolworthsAdapter",
]
