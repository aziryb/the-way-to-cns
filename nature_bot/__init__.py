"""Nature文献蛋白质挖掘机器人包。"""

from .search import (
    ArticleRecord,
    CrossrefSearchConfig,
    DEFAULT_PUBLISHERS,
    EuropePMCSearchConfig,
    search_nature_articles,
)

__all__ = [
    "ArticleRecord",
    "CrossrefSearchConfig",
    "EuropePMCSearchConfig",
    "DEFAULT_PUBLISHERS",
    "search_nature_articles",
]
