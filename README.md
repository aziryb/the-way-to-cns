
# the-way-to-cns
# Nature文献蛋白质挖掘机器人

该项目旨在构建一个以“网页为载体”的 Nature 蛋白质挖掘机器人。整体分为**轻量后端 API** + **纯前端页面**两层，用户只需打开网页即可发起关键词+时间范围的检索、查看返回的文章 URL，并为后续的蛋白质分析奠定数据基础。

## 当前迭代目标

1. 通过 Crossref Works API + Europe PMC 搜索接口（均无需额外 API Key）聚合 Nature / Cell Press / Science 及其子刊（基于 DOI 前缀与 Publisher 过滤）。
2. 后端提供 `/api/search` REST 端点，封装速率控制、邮箱策略、缓存、多源去重；并提供 `/api/publishers` 供前端动态列出可选出版方。
3. 前端提供一个静态页面，可填写关键词、日期、出版方复选框，直接消费后端接口并展示文章标题/DOI/来源。
4. 为后续文章抽取、蛋白质 NER、UniProt 富集等模块预留扩展点。

## 技术栈与依赖

- Python 3.10+
- 后端：FastAPI + Uvicorn（部署时可容器化，或托管于 serverless）
- HTTP 客户端：requests
- 数据源：Crossref、Europe PMC（均按 DOI 前缀 10.1038 过滤）
- 时间处理：python-dateutil
- 前端：纯 HTML + CSS + 原生 JavaScript

运行方式（开发模式）：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export CROSSREF_CONTACT_EMAIL=you@example.com  # 推荐提供真实邮箱
uvicorn backend.app:app --reload --port 8000
# 浏览器访问 http://localhost:8000
```

## 目录规划

- `backend/`
  - `app.py`：FastAPI 应用，提供 `/api/search` 并挂载前端静态资源。
- `frontend/`
  - `index.html`：单页应用表单 + 结果渲染。
- `nature_bot/`
  - `search.py`：多数据源搜索聚合器，内置 Nature/Cell Press/Science 预置配置。

> 提示：Europe PMC 接口无需 API Key；Crossref 建议提供真实 contact email（`CROSSREF_CONTACT_EMAIL`）以享受更稳定的限流策略。模块内部已包含 10 分钟内存缓存，避免重复访问外部服务。整套网页仅依赖一个 FastAPI 进程 + 原生 HTML/JS，可在本地或任意 Serverless/容器平台运行，不需要额外硬件或昂贵服务。

后续迭代将继续填充文章解析、NER、UniProt 富集等功能，均可通过扩展 API 与前端交互。

