"""
title: STACKIT sources and web research
author: STACKIT Bienenelfe Demo
version: 1.0.0
requirements: httpx
"""

import os
import httpx


class Tools:
    def __init__(self):
        self.citation = False

    async def _call(self, path, params):
        async with httpx.AsyncClient(timeout=90) as c:
            r = await c.get(
                "http://knowledge:8090" + path,
                params=params,
                headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
            )
            r.raise_for_status()
            return r.json()

    async def search_stackit_knowledge(self, query: str, source: str = "") -> dict:
        """Search all STACKIT knowledge by default, including Cloud Framework solution/partner assets. Avoid restricting solution/migration discovery to product docs; use short German or English queries. source: terraform, cli, sdk-go, sdk-python, sdk-java, docs, framework, website, landing-zone, pim, or empty for all. Returns URLs and exact source extracts."""
        return (
            await self._call("/search", {"q": query, **({"source": source} if source else {})})
        )[:4]

    async def list_server_flavors(self, vcpus: int, region: str = "") -> dict:
        """List all published non-deprecated VM server flavors with an exact number of vCPUs. Use for flavor/CPU questions, not database flavors. Includes RAM, hardware, regions and SKU citations. Empty region means all regions. Catalogue is not live capacity."""
        return await self._call(
            "/pim/flavors", {"vcpus": vcpus, **({"region": region} if region else {})}
        )

    async def search_pim_skus(self, query: str, language: str = "en") -> dict:
        """Search full STACKIT PIM SKU catalogue. Preserves exact price strings, currency, unit, denominator, region, validity and deprecation. Does not prove live capacity."""
        return await self._call("/pim/skus", {"q": query, "language": language, "limit": 5})

    async def get_pim_sku(self, sku_id: str, language: str = "en") -> dict:
        """Get one exact SKU, including all price and unit fields."""
        return await self._call("/pim/skus/" + sku_id, {"language": language})

    async def compare_pim_skus(self, comma_separated_ids: str, language: str = "en") -> dict:
        """Return complete SKU records side by side for comparison. Never assume zero in one price field means free."""
        return await self._call("/pim/compare", {"ids": comma_separated_ids, "language": language})

    async def search_stackit_repository(self, repository: str, query: str) -> dict:
        """Search literal code or filenames across complete cloned source. repository: terraform, cli, sdk-go, sdk-python, sdk-java, landing-zone. Returns exact commit, path, line and source URL."""
        return await self._call("/repository/" + repository + "/search", {"q": query})

    async def read_repository_file(
        self, repository: str, path: str, start_line: int = 1, end_line: int = 160
    ) -> dict:
        """Read exact source at indexed development commit. repository: terraform, cli, sdk-go, sdk-python, sdk-java, landing-zone. Returns immutable GitHub citation URL."""
        return await self._call(
            "/repository/" + repository + "/file",
            {"path": path, "start_line": start_line, "end_line": end_line},
        )

    async def search_web(self, query: str) -> dict:
        """Research the public internet using a locally operated search proxy. Returns source URLs and excerpts."""
        return await self._call("/web/search", {"q": query})

    async def read_public_source(self, url: str) -> dict:
        """Read a public HTTPS document or PDF. Internal IPs, cloud metadata and local files are blocked."""
        return await self._call("/fetch", {"url": url})
