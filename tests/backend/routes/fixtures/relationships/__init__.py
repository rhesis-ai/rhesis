"""
Relationship Fixtures Package

This package provides fixtures for complex entity relationships and combinations.
Each module focuses on relationships between specific entity types.

Modules:
- associations.py: Many-to-many associations between entities
"""

from .associations import *

__all__ = [
    # Associations
    "requirement_with_metrics",
]
