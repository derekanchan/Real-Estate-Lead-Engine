from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.feed import FeedSourceAdapter
from app.services.source_adapters.manual import ManualOpportunitySourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter

__all__ = [
    "ManualOpportunitySourceAdapter",
    "CompanyCareersSourceAdapter",
    "FeedSourceAdapter",
    "StructuredApiSourceAdapter",
]
