from __future__ import annotations

import json
from typing import Any

from loguru import logger

from agentportcore.engine.infrastructure.knowledge.sources.base import (
    KnowledgeSource,
    SourceFetchResult,
)


class NotionKnowledgeSource(KnowledgeSource):
    kind = "notion"

    async def fetch(self, uri: str, **kwargs: Any) -> SourceFetchResult:
        token = kwargs.get("token")
        page_id = kwargs.get("page_id") or uri

        if not token:
            return SourceFetchResult(
                error="Notion integration_token required",
                status="failed",
            )

        try:
            import httpx

            headers = {
                "Authorization": f"Bearer {token}",
                "Notion-Version": "2022-06-28",
            }

            blocks_text = await self._fetch_blocks(token, page_id, headers)
            page_info = await self._fetch_page(token, page_id, headers)

            title = ""
            if page_info:
                props = page_info.get("properties", {})
                title_field = props.get("title") or props.get("Name")
                if title_field and title_field.get("title"):
                    title = "".join(t.get("plain_text", "") for t in title_field["title"])

            text_content = f"# {title or page_id}\n\n{blocks_text}"

            return SourceFetchResult(
                text=text_content,
                source_url=f"https://www.notion.so/{page_id.replace('-', '')}",
                content_type="text/markdown",
                file_name=title or page_id,
                file_ext=".md",
                metadata={"notion_page_id": page_id},
            )
        except Exception as exc:
            logger.error(f"notion fetch failed: {exc}")
            return SourceFetchResult(error=str(exc), status="failed")

    async def _fetch_page(self, token: str, page_id: str, headers: dict) -> dict | None:
        try:
            import httpx

            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(
                    f"https://api.notion.com/v1/pages/{page_id}", headers=headers
                )
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            pass
        return None

    async def _fetch_blocks(
        self, token: str, page_id: str, headers: dict, depth: int = 0
    ) -> str:
        import httpx

        if depth > 4:
            return ""

        out_lines: list[str] = []
        cursor: str | None = None

        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                url = f"https://api.notion.com/v1/blocks/{page_id}/children?page_size=100"
                if cursor:
                    url += f"&start_cursor={cursor}"
                resp = await client.get(url, headers=headers)
                if resp.status_code != 200:
                    break
                data = resp.json()

                for block in data.get("results", []):
                    btype = block.get("type")
                    bdata = block.get(btype, {})
                    text = self._extract_text(bdata)
                    if text:
                        indent = "  " * depth
                        if btype in ("heading_1",):
                            out_lines.append(f"{indent}# {text}")
                        elif btype in ("heading_2",):
                            out_lines.append(f"{indent}## {text}")
                        elif btype in ("heading_3",):
                            out_lines.append(f"{indent}### {text}")
                        elif btype == "bulleted_list_item":
                            out_lines.append(f"{indent}- {text}")
                        elif btype == "numbered_list_item":
                            out_lines.append(f"{indent}1. {text}")
                        elif btype == "paragraph":
                            out_lines.append(f"{indent}{text}")
                        else:
                            out_lines.append(f"{indent}{text}")

                    if block.get("has_children"):
                        child_text = await self._fetch_blocks(
                            token, block["id"], headers, depth + 1
                        )
                        if child_text:
                            out_lines.append(child_text)

                if not data.get("has_more"):
                    break
                cursor = data.get("next_cursor")
                if not cursor:
                    break

        return "\n".join(out_lines)

    @staticmethod
    def _extract_text(bdata: dict) -> str:
        rich = bdata.get("rich_text", [])
        if isinstance(rich, list):
            return "".join(t.get("plain_text", "") for t in rich)
        return str(bdata) if bdata else ""


class WebhookKnowledgeSource(KnowledgeSource):
    kind = "webhook"

    async def fetch(self, uri: str, **kwargs: Any) -> SourceFetchResult:
        method = kwargs.get("method", "GET").upper()
        headers = kwargs.get("headers") or {}
        payload = kwargs.get("payload")

        try:
            import httpx

            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                if method == "GET":
                    resp = await client.get(uri, headers=headers)
                else:
                    resp = await client.request(
                        method, uri, headers=headers, json=payload, content=payload
                    )

                if resp.status_code >= 400:
                    return SourceFetchResult(
                        error=f"HTTP {resp.status_code}: {resp.text[:500]}",
                        status="failed",
                    )

                ctype = resp.headers.get("content-type", "")
                text = resp.text
                if "application/json" in ctype:
                    text = json.dumps(resp.json(), ensure_ascii=False, indent=2)

                return SourceFetchResult(
                    text=text,
                    source_url=uri,
                    content_type=ctype,
                    file_name=uri.split("/")[-1][:64] or "webhook_payload",
                    file_ext=".json" if "json" in ctype else ".txt",
                    metadata={"http_status": resp.status_code},
                )
        except Exception as exc:
            logger.error(f"webhook fetch failed: {exc}")
            return SourceFetchResult(error=str(exc), status="failed")


class DatabaseKnowledgeSource(KnowledgeSource):
    kind = "database"

    async def fetch(self, uri: str, **kwargs: Any) -> SourceFetchResult:
        dialect = kwargs.get("dialect", "postgres").lower()
        host = kwargs.get("host", "")
        port = kwargs.get("port")
        dbname = kwargs.get("database", "")
        user = kwargs.get("user", "")
        password = kwargs.get("password", "")
        table = kwargs.get("table", "")
        sql = kwargs.get("sql")
        limit = kwargs.get("limit", 500)

        if not sql and not table:
            return SourceFetchResult(
                error="either 'sql' or 'table' parameter required",
                status="failed",
            )

        rows = []
        columns = []

        try:
            if dialect in ("postgres", "postgresql", "pg"):
                import asyncpg

                conn_str = kwargs.get("connection_string") or (
                    f"postgresql://{user}:{password}@{host}:{port or 5432}/{dbname}"
                )
                async with asyncpg.create_pool(conn_str, min_size=1, max_size=2) as pool:
                    async with pool.acquire() as conn:
                        query = sql or f"SELECT * FROM {table} LIMIT {limit}"
                        result = await conn.fetch(query)
                        columns = [desc for desc in result[0].keys()] if result else []
                        rows = [list(r.values()) for r in result]

            elif dialect in ("mysql", "mariadb"):
                try:
                    import aiomysql
                except ImportError:
                    return SourceFetchResult(
                        error="aiomysql not installed; install with: pip install aiomysql",
                        status="failed",
                    )

                async with aiomysql.create_pool(
                    host=host,
                    port=port or 3306,
                    user=user,
                    password=password,
                    db=dbname,
                    minsize=1,
                    maxsize=2,
                ) as pool:
                    async with pool.acquire() as conn:
                        async with conn.cursor() as cur:
                            query = sql or f"SELECT * FROM {table} LIMIT {limit}"
                            await cur.execute(query)
                            columns = [d[0] for d in cur.description] if cur.description else []
                            rows = await cur.fetchall()

            else:
                return SourceFetchResult(
                    error=f"unsupported dialect: {dialect} (use postgres/mysql)",
                    status="failed",
                )

        except Exception as exc:
            logger.error(f"database fetch failed: {exc}")
            return SourceFetchResult(error=str(exc), status="failed")

        if not rows:
            return SourceFetchResult(
                text="",
                source_url=uri,
                content_type="text/csv",
                file_name=table or "query_result",
                file_ext=".csv",
                metadata={"row_count": 0},
            )

        lines = [",".join(columns)]
        for row in rows:
            cells = []
            for val in row:
                s = str(val).replace('"', '""') if val is not None else ""
                cells.append(f'"{s}"' if "," in s or '"' in s else s)
            lines.append(",".join(cells))

        text_content = "\n".join(lines)

        return SourceFetchResult(
            text=text_content,
            source_url=f"{dialect}://{host}/{dbname}/{table or 'sql'}",
            content_type="text/csv",
            file_name=table or "query_result",
            file_ext=".csv",
            metadata={"row_count": len(rows), "column_count": len(columns)},
        )