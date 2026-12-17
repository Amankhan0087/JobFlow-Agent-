"""
JobFlow job sources: official APIs and public feeds that return full job postings.
Add a source by writing a Source subclass and listing it here.
"""

from .arbeitnow import ArbeitnowSource
from .himalayas import HimalayasSource
from .remotive import RemotiveSource

SOURCES = {cls.name: cls for cls in (ArbeitnowSource, RemotiveSource, HimalayasSource)}

__all__ = ["SOURCES", "ArbeitnowSource", "RemotiveSource", "HimalayasSource"]
