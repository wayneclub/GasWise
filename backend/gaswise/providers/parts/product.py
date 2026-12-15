"""Compatibility exports for product evidence."""

from gaswise.modules.parts.adapters import product as _product
from gaswise.modules.parts.public import queries

compact = queries.compact
brand_key = queries.brand_key
clean = _product.clean
ProductHTML = _product.ProductHTML
identify_amazon = _product.identify_amazon
