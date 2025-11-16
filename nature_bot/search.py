"""Nature/Cell/Science 文章搜索模块，支持多数据源聚合。"""

from __future__ import annotations

import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence

import requests
from dateutil import parser as date_parser

__all__ = [
    "search_nature_articles",
    "ArticleRecord",
    "CrossrefSearchConfig",
    "EuropePMCSearchConfig",
]

logger = logging.getLogger(__name__)

CROSSREF_API_URL = "https://api.crossref.org/works"
EUROPE_PMC_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
DEFAULT_USER_AGENT_APP = "NatureProteinMiner/0.4"
FALLBACK_CONTACT_EMAIL = "anonymous@localhost"
MAX_BACKOFF_SECONDS = 6.0
CACHE_TTL_SECONDS = 600.0


@dataclass(frozen=True)
class ArticleRecord:
    source: str
    title: Optional[str]
    url: Optional[str]
    doi: Optional[str]
    publication_date: Optional[str]

    def identity(self) -> Optional[str]:
        if self.doi:
            return self.doi.lower()
        if self.url:
            return self.url
        if self.title:
            return f"{self.source}:{self.title.lower()}"
        return None

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "title": self.title,
            "url": self.url,
            "doi": self.doi,
            "publication_date": self.publication_date,
        }

    def clone(self) -> "ArticleRecord":
        return replace(self)


@dataclass(frozen=True)
class PublisherProfile:
    key: str
    label: str
    prefixes: Sequence[str]
    epmc_publishers: Sequence[str]


DEFAULT_PUBLISHERS: Dict[str, PublisherProfile] = {
    "nature": PublisherProfile(
        key="nature",
        label="Nature / Springer Nature",
        prefixes=("10.1038",),
        epmc_publishers=("Springer Nature",),
    ),
    "cell": PublisherProfile(
        key="cell",
        label="Cell Press",
        prefixes=(
            "10.1016/j.cell",
            "10.1016/j.molcel",
            "10.1016/j.devcel",
            "10.1016/j.cmet",
            "10.1016/j.neuron",
            "10.1016/j.immuni",
            "10.1016/j.stem",
        ),
        epmc_publishers=("Cell Press",),
    ),
    "science": PublisherProfile(
        key="science",
        label="Science / AAAS",
        prefixes=("10.1126/science", "10.1126/scitranslmed", "10.1126/sciadv"),
        epmc_publishers=("American Association for the Advancement of Science",),
    ),
}


class SearchProvider(ABC):
    name: str

    def __init__(self) -> None:
        self._session = requests.Session()

    def close(self) -> None:
        self._session.close()

    def search(
        self,
        keywords: Sequence[str],
        start: date,
        end: date,
        max_results: int,
        *,
        use_cache: bool,
    ) -> List[ArticleRecord]:
        cache_key = self._cache_key(keywords, start, end, max_results)
        if use_cache:
            cached = _cache_get(cache_key)
            if cached is not None:
                logger.debug("命中缓存: %s (%d 条)", cache_key, len(cached))
                return [record.clone() for record in cached[:max_results]]

        records = self._search_impl(keywords, start, end, max_results)
        if use_cache and records:
            _cache_set(cache_key, records)
        return [record.clone() for record in records]

    @abstractmethod
    def _search_impl(
        self,
        keywords: Sequence[str],
        start: date,
        end: date,
        max_results: int,
    ) -> List[ArticleRecord]:
        raise NotImplementedError

    @abstractmethod
    def _cache_key(
        self,
        keywords: Sequence[str],
        start: date,
        end: date,
        max_results: int,
    ) -> str:
        raise NotImplementedError


@dataclass(slots=True)
class CrossrefSearchConfig:
    prefixes: Sequence[str]
    rows_per_page: int = 25
    max_requests: int = 20
    polite_sleep: float = 1.0
    timeout: float = 30.0
    retry_attempts: int = 3
    base_url: str = CROSSREF_API_URL


@dataclass(slots=True)
class EuropePMCSearchConfig:
    prefixes: Sequence[str]
    publisher_filters: Sequence[str]
    page_size: int = 25
    max_requests: int = 20
    polite_sleep: float = 1.0
    timeout: float = 30.0
    base_url: str = EUROPE_PMC_URL


class CrossrefSearchProvider(SearchProvider):
    name = "crossref"

    def __init__(self, config: CrossrefSearchConfig, contact_email: str) -> None:
        super().__init__()
        self.config = config
        self.contact_email = contact_email or FALLBACK_CONTACT_EMAIL
        user_agent = f"{DEFAULT_USER_AGENT_APP} (mailto:{self.contact_email})"
        self._session.headers.update({"User-Agent": user_agent})

    def _cache_key(self, keywords: Sequence[str], start: date, end: date, max_results: int) -> str:
        normalized = ",".join(sorted(kw.lower() for kw in keywords))
        prefixes = ",".join(sorted(self.config.prefixes))
        return f"{self.name}|{normalized}|{start.isoformat()}|{end.isoformat()}|{max_results}|{prefixes}"

    def _search_impl(
        self,
        keywords: Sequence[str],
        start: date,
        end: date,
        max_results: int,
    ) -> List[ArticleRecord]:
        if max_results <= 0 or not self.config.prefixes:
            return []

        params = {
            "query": " ".join(keywords),
            "filter": _build_crossref_filter(start, end, self.config.prefixes),
            "rows": min(self.config.rows_per_page, max_results),
            "cursor": "*",
            "mailto": self.contact_email,
        }

        results: List[ArticleRecord] = []
        requests_made = 0

        while len(results) < max_results and requests_made < self.config.max_requests:
            requests_made += 1
            message = _fetch_crossref_page(
                session=self._session,
                base_url=self.config.base_url,
                params=params,
                timeout=self.config.timeout,
                retry_attempts=self.config.retry_attempts,
            )
            items = message.get("items", [])
            if not items:
                break

            for item in items:
                record = _parse_crossref_item(item, self.config.prefixes)
                if not record:
                    continue
                results.append(record)
                if len(results) >= max_results:
                    break

            next_cursor = message.get("next-cursor")
            if not next_cursor:
                break
            params["cursor"] = next_cursor
            time.sleep(max(self.config.polite_sleep, 0.0))

        return results


class EuropePMCSearchProvider(SearchProvider):
    name = "europe_pmc"

    def __init__(self, config: EuropePMCSearchConfig) -> None:
        super().__init__()
        self.config = config

    def _cache_key(self, keywords: Sequence[str], start: date, end: date, max_results: int) -> str:
        normalized = ",".join(sorted(kw.lower() for kw in keywords))
        publishers = ",".join(sorted(self.config.publisher_filters))
        return f"{self.name}|{normalized}|{start.isoformat()}|{end.isoformat()}|{max_results}|{publishers}"

    def _search_impl(
        self,
        keywords: Sequence[str],
        start: date,
        end: date,
        max_results: int,
    ) -> List[ArticleRecord]:
        if max_results <= 0:
            return []

        query = self._build_query(keywords, start, end)
        params = {
            "query": query,
            "format": "json",
            "pageSize": min(self.config.page_size, max_results),
            "resultType": "lite",
            "cursorMark": "*",
        }

        results: List[ArticleRecord] = []
        requests_made = 0

        while len(results) < max_results and requests_made < self.config.max_requests:
            requests_made += 1
            try:
                response = self._session.get(self.config.base_url, params=params, timeout=self.config.timeout)
                response.raise_for_status()
                payload = response.json()
            except requests.RequestException as exc:
                logger.warning("Europe PMC 请求失败：%s", exc)
                break

            result_block = (payload.get("resultList") or {}).get("result") or []
            for item in result_block:
                record = _parse_europe_pmc_item(item, self.config.prefixes)
                if not record:
                    continue
                results.append(record)
                if len(results) >= max_results:
                    break

            next_cursor = payload.get("nextCursorMark")
            if not next_cursor or not result_block:
                break
            params["cursorMark"] = next_cursor
            time.sleep(max(self.config.polite_sleep, 0.0))

        return results

    def _build_query(self, keywords: Sequence[str], start: date, end: date) -> str:
        keyword_clause = " AND ".join(f'("{kw}")' for kw in keywords)
        date_clause = f"FIRST_PDATE:[{start.isoformat()} TO {end.isoformat()}]"
        publisher_clause = ""
        if self.config.publisher_filters:
            publisher_clause = " AND (" + " OR ".join(f'PUBLISHER:"{pub}"' for pub in self.config.publisher_filters) + ")"
        return f"({keyword_clause}){publisher_clause} AND {date_clause}"


def search_nature_articles(
    keywords: Sequence[str] | str,
    start_date: str,
    end_date: str,
    *,
    limit: int = 100,
    contact_email: Optional[str] = None,
    use_cache: bool = True,
    publishers: Optional[Sequence[str]] = None,
) -> List[ArticleRecord]:
    normalized_keywords = _normalize_keywords(keywords)
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")
    if start > end:
        raise ValueError("start_date 不能晚于 end_date")

    resolved_email = contact_email or os.getenv("CROSSREF_CONTACT_EMAIL") or FALLBACK_CONTACT_EMAIL
    if resolved_email == FALLBACK_CONTACT_EMAIL:
        logger.warning("未提供 contact_email，Crossref 将以匿名邮箱访问（可能触发更严格限流）。")

    selected_profiles = _resolve_profiles(publishers)
    all_prefixes = sorted({prefix for profile in selected_profiles for prefix in profile.prefixes})
    epmc_publishers = sorted({pub for profile in selected_profiles for pub in profile.epmc_publishers})

    providers: List[SearchProvider] = []
    if all_prefixes:
        providers.append(CrossrefSearchProvider(CrossrefSearchConfig(prefixes=all_prefixes), resolved_email))
    if epmc_publishers:
        providers.append(
            EuropePMCSearchProvider(
                EuropePMCSearchConfig(prefixes=all_prefixes, publisher_filters=epmc_publishers),
            ),
        )

    if not providers:
        raise ValueError("未找到可用的数据源，请检查 publisher 配置。")

    try:
        aggregated: List[ArticleRecord] = []
        seen = set()
        for provider in providers:
            remaining = limit - len(aggregated)
            if remaining <= 0:
                break
            chunk = provider.search(
                keywords=normalized_keywords,
                start=start,
                end=end,
                max_results=remaining,
                use_cache=use_cache,
            )
            for record in chunk:
                key = record.identity()
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                aggregated.append(record)
                if len(aggregated) >= limit:
                    break
        return aggregated
    finally:
        for provider in providers:
            provider.close()


def _normalize_keywords(keywords: Sequence[str] | str) -> List[str]:
    values: Iterable[str]
    if isinstance(keywords, str):
        values = [keywords]
    else:
        values = keywords
    normalized = [kw.strip() for kw in values if kw and kw.strip()]
    if not normalized:
        raise ValueError("keywords 至少需要一个非空词。")
    return normalized


def _parse_date(raw: str, field_name: str) -> date:
    try:
        parsed = date_parser.isoparse(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{field_name} 不是合法的 ISO 日期：{raw}") from exc
    return parsed.date()


def _resolve_profiles(publisher_keys: Optional[Sequence[str]]) -> List[PublisherProfile]:
    if not publisher_keys:
        publisher_keys = ("nature",)
    resolved: List[PublisherProfile] = []
    for key in publisher_keys:
        profile = DEFAULT_PUBLISHERS.get(key.lower())
        if not profile:
            raise ValueError(f"未知的 publisher: {key}")
        resolved.append(profile)
    return resolved


def _build_crossref_filter(start: date, end: date, prefixes: Sequence[str]) -> str:
    filters = [
        f"from-pub-date:{start.isoformat()}",
        f"until-pub-date:{end.isoformat()}",
    ]
    filters.extend(f"prefix:{prefix.strip()}" for prefix in prefixes if prefix.strip())
    return ",".join(filters)


def _parse_crossref_item(item: dict, prefixes: Sequence[str]) -> Optional[ArticleRecord]:
    doi = item.get("DOI")
    if not doi or not _doi_matches_prefix(doi, prefixes):
        return None
    title_list = item.get("title") or []
    title = title_list[0] if title_list else None
    url = _extract_primary_url(item) or _doi_to_nature_url(doi)
    publication_date = _extract_crossref_pubdate(item)
    return ArticleRecord(
        source="crossref",
        title=title,
        url=url,
        doi=doi,
        publication_date=publication_date,
    )


def _parse_europe_pmc_item(item: dict, prefixes: Sequence[str]) -> Optional[ArticleRecord]:
    doi = item.get("doi")
    if not doi or not _doi_matches_prefix(doi, prefixes):
        return None
    url = _doi_to_nature_url(doi)
    title = item.get("title")
    publication_date = item.get("firstPublicationDate") or _safe_join_date(item)
    return ArticleRecord(
        source="europe_pmc",
        title=title,
        url=url,
        doi=doi,
        publication_date=publication_date,
    )


def _safe_join_date(item: dict) -> Optional[str]:
    year = item.get("pubYear")
    month = item.get("month")
    day = item.get("day")
    components = [year, month, day]
    if not any(components):
        return None
    filtered = [str(part) for part in components if part]
    return "-".join(filtered)


def _extract_crossref_pubdate(item: dict) -> Optional[str]:
    for key in ("published-print", "published-online"):
        block = item.get(key)
        if not block:
            continue
        parts = block.get("date-parts")
        if parts and isinstance(parts, list) and parts[0]:
            return "-".join(str(part) for part in parts[0])
    return None


def _extract_primary_url(item: dict) -> Optional[str]:
    url = item.get("URL")
    if url and "nature.com" in url:
        return url
    for link in item.get("link") or []:
        href = link.get("URL")
        if href and "nature.com" in href:
            return href
    return None


def _doi_to_nature_url(doi: str) -> Optional[str]:
    if "/" not in doi:
        return None
    suffix = doi.split("/", 1)[1]
    return f"https://www.nature.com/articles/{suffix}"


def _doi_matches_prefix(doi: str, prefixes: Sequence[str]) -> bool:
    doi_lower = doi.lower()
    return any(doi_lower.startswith(prefix.lower()) for prefix in prefixes)


def _fetch_crossref_page(
    session: requests.Session,
    base_url: str,
    params: dict,
    timeout: float,
    retry_attempts: int,
) -> dict:
    attempts = max(retry_attempts, 1)
    for attempt in range(1, attempts + 1):
        try:
            response = session.get(base_url, params=params, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt >= attempts:
                raise NatureSearchTransientError("Crossref 请求连接失败") from exc
            _sleep_backoff(attempt)
            continue
        except requests.RequestException as exc:
            raise NatureSearchFatalError("Crossref 请求失败") from exc

        status_code = response.status_code
        if status_code == 429:
            if attempt >= attempts:
                raise NatureSearchTransientError("Crossref 返回 429，已达最大重试次数")
            _sleep_backoff(attempt)
            continue
        if 400 <= status_code < 500:
            raise NatureSearchFatalError(f"Crossref 返回 {status_code}，请检查查询参数")

        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            if attempt >= attempts:
                raise NatureSearchTransientError("Crossref 服务器错误") from exc
            _sleep_backoff(attempt)
            continue

        try:
            payload = response.json()
        except ValueError as exc:
            if attempt >= attempts:
                raise NatureSearchTransientError("Crossref 响应无法解析 JSON") from exc
            _sleep_backoff(attempt)
            continue

        message = payload.get("message")
        if not isinstance(message, dict):
            raise NatureSearchFatalError("Crossref 响应缺少 message 字段")
        return message

    raise NatureSearchTransientError("无法从 Crossref 取得有效响应")


def _sleep_backoff(attempt: int) -> None:
    delay = min(MAX_BACKOFF_SECONDS, 0.5 * attempt**2)
    time.sleep(delay)


class NatureSearchError(Exception):
    """搜索模块基础异常。"""


class NatureSearchFatalError(NatureSearchError):
    """无需重试的错误。"""


class NatureSearchTransientError(NatureSearchError):
    """可以通过重试恢复的错误。"""


@dataclass
class _CacheEntry:
    timestamp: float
    results: List[ArticleRecord]


_CACHE: Dict[str, _CacheEntry] = {}


def _cache_get(key: str) -> Optional[List[ArticleRecord]]:
    entry = _CACHE.get(key)
    if not entry:
        return None
    if time.monotonic() - entry.timestamp > CACHE_TTL_SECONDS:
        _CACHE.pop(key, None)
        return None
    return entry.results


def _cache_set(key: str, results: List[ArticleRecord]) -> None:
    _CACHE[key] = _CacheEntry(timestamp=time.monotonic(), results=[record.clone() for record in results])
