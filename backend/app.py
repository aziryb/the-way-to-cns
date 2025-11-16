"""FastAPI 轻量后端，提供搜索端点并服务静态前端。"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import List, Optional, Sequence

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from nature_bot.search import DEFAULT_PUBLISHERS, NatureSearchError, search_nature_articles

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Nature Protein Miner",
    version="0.2.0",
    description="轻量后端：封装 Crossref 搜索并为前端提供 REST 接口。",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
INDEX_FILE = FRONTEND_DIR / "index.html"


@app.get("/api/publishers")
def list_publishers() -> JSONResponse:
    data = [
        {
            "key": key,
            "label": profile.label,
        }
        for key, profile in DEFAULT_PUBLISHERS.items()
    ]
    return JSONResponse({"publishers": data})


@app.get("/api/search")
def api_search(
    keywords: Sequence[str] = Query(
        ...,
        description="可多次提供的关键词参数：?keywords=protein&keywords=cryo-EM",
    ),
    start_date: str = Query(..., description="YYYY-MM-DD"),
    end_date: str = Query(..., description="YYYY-MM-DD"),
    limit: int = Query(20, ge=1, le=200, description="最多返回多少篇文章"),
    publishers: Optional[Sequence[str]] = Query(
        None,
        description="可选的出版方过滤：nature/cell/science，可多选",
    ),
) -> JSONResponse:
    keyword_list = _expand_keywords(keywords)
    if not keyword_list:
        raise HTTPException(status_code=400, detail="至少需要一个关键词。")

    try:
        records = search_nature_articles(
            keywords=keyword_list,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            publishers=publishers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NatureSearchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return JSONResponse(
        {
            "count": len(records),
            "results": [record.to_dict() for record in records],
        }
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/")
def index() -> FileResponse:
    if not INDEX_FILE.exists():
        raise HTTPException(status_code=404, detail="前端尚未构建。")
    return FileResponse(INDEX_FILE)


def _expand_keywords(values: Sequence[str]) -> List[str]:
    expanded: List[str] = []
    for raw in values:
        if not raw:
            continue
        chunks = re.split(r"[,\\n]+", raw)
        for chunk in chunks:
            candidate = chunk.strip()
            if candidate:
                expanded.append(candidate)
    return expanded
