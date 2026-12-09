"""Bounded research and generation for every STACKIT assistant turn.

The model plans once; the server executes a finite, deduplicated read set.
No answer templates and no recursive native tool execution.
"""

import asyncio, hashlib, json, re, time, uuid
from pathlib import Path
import httpx
from fastapi.responses import JSONResponse, StreamingResponse
from quality import as_sse
from context_budget import fit_context
import runtime_config as config
from routing import Route, conversation, planning_messages, reference_edit, selection, Evidence
from progress import report, stream as progress_stream

SCHEMA = json.loads(Path(__file__).with_name("provider-schema.json").read_text())
PROVIDER = next(iter(SCHEMA["provider_schemas"].values()))
CATALOG = {
    kind: sorted(PROVIDER[key])
    for kind, key in [("resources", "resource_schemas"), ("data", "data_source_schemas")]
}


def text(message):
    value = message.get("content", "")
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def compact(block):
    out = {}
    for name, a in block.get("attributes", {}).items():
        item = {k: a[k] for k in ("type", "required", "optional", "computed") if k in a}
        if a.get("description"):
            item["description"] = a["description"][:90]
        if "nested_type" in a:
            item["nesting_mode"] = a["nested_type"]["nesting_mode"]
            item["attributes"] = compact({"attributes": a["nested_type"]["attributes"]})
        item.update(
            {k: a[k] for k in ("type", "required", "optional", "computed", "sensitive") if k in a}
        )
        out[name] = item
    for name, a in block.get("block_types", {}).items():
        out[name] = {
            "block_nesting": a["nesting_mode"],
            "min_items": a.get("min_items"),
            "attributes": compact(a["block"]),
        }
    return out


def related_resources(names):
    """Expand required identifier relationships from the actual schema.

    This supplies dependency evidence, not predefined answers or deployments.
    Conditional requirements documented by a provider count as requirements.
    """
    available = PROVIDER["resource_schemas"]
    ordered = []
    seen = set()

    def visit(name):
        if name in seen or name not in available:
            return
        seen.add(name)
        ordered.append(name)
        for field, spec in available[name]["block"].get("attributes", {}).items():
            if not spec.get("required") and not re.search(
                r"\brequired\b", spec.get("description", ""), re.I
            ):
                continue
            if field == "project_id":
                continue
            stem = (
                field[:-4]
                if field.endswith("_ids")
                else (
                    field[:-3]
                    if field.endswith("_id")
                    else (field[:-1] if field.endswith("s") else "")
                )
            )
            if not stem:
                continue
            target = "stackit_" + stem
            matches = [key for key in available if key.endswith("_" + stem)]
            if target in available:
                visit(target)
            elif len(matches) == 1:
                visit(matches[0])

    for name in names:
        visit(name)
    return ordered[: (config.options("terraform") or config.Terraform()).resources]


def schema_text(block, indent=""):
    rows = []
    for name, a in block.get("attributes", {}).items():
        mode = (
            "REQUIRED"
            if a.get("required")
            else ("optional" if a.get("optional") else "READ-ONLY (reference only)")
        )
        description = a.get("description", "")[
            : (config.options("terraform") or config.Terraform()).schema_description_chars
        ]
        if "nested_type" in a:
            nested = a["nested_type"]
            opening = "{" if nested["nesting_mode"] == "single" else "[{"
            closing = "}" if nested["nesting_mode"] == "single" else "}]"
            rows.append(indent + name + " = " + opening + " # " + mode + " " + description)
            rows.append(schema_text({"attributes": nested["attributes"]}, indent + "  "))
            rows.append(indent + closing)
        else:
            rows.append(
                indent
                + name
                + " = <"
                + json.dumps(a.get("type", "unknown"))
                + "> # "
                + mode
                + " "
                + description
            )
    for name, a in block.get("block_types", {}).items():
        rows.append(indent + name + " { # BLOCK " + a["nesting_mode"])
        rows.append(schema_text(a["block"], indent + "  "))
        rows.append(indent + "}")
    return "\n".join(rows)


def code_from(answer):
    blocks = re.findall(r"```(?:hcl|terraform|tf)\s*\n(.*?)```", answer, re.S | re.I)
    if len(blocks) != 1:
        return None
    return blocks[0].strip() + "\n"


def answer_policy():
    snap = config.current()
    profile = config.profile()
    texts = [config.render(snap.texts["answer"], assistant_name=profile.name)]
    for plugin in config.active_plugins().values():
        if plugin.id in snap.plugin_texts:
            values = {"assistant_name": profile.name}
            if plugin.kind == "terraform":
                values["provider_version"] = snap.options[plugin.id].provider_version
            texts.append(config.render(snap.plugin_texts[plugin.id], **values))
    return "\n\n".join(texts)


async def llm(client, messages, stage="answer", code=False, schema=None, planning_tokens=None):
    snap = config.current()
    profile = config.profile()
    limits = snap.settings.limits
    max_tokens = (
        min(planning_tokens or limits.planning_tokens, 8192)
        if stage == "planning"
        else min(
            profile.parameters.max_tokens,
            config.options("terraform").tokens
            if code and config.options("terraform")
            else limits.knowledge_tokens,
        )
    )
    effort = (
        "none"
        if stage in ("planning", "repair", "fallback")
        else profile.parameters.reasoning_effort
    )
    body = {
        "model": snap.settings.backend_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": profile.parameters.temperature,
        "reasoning_effort": effort,
        "stream": False,
    }
    if stage == "planning":
        body["response_format"] = (
            {
                "type": "json_schema",
                "json_schema": {"name": "task_route", "schema": schema, "strict": True},
            }
            if schema
            else {"type": "json_object"}
        )
    await fit_context(body, client)
    response = await client.post("http://kolibri:8000/v1/chat/completions", json=body)
    response.raise_for_status()
    result = response.json()
    content = result["choices"][0]["message"].get("content") or ""
    if not content and stage == "planning":
        raise ValueError("Planner returned no visible answer")
    return content, result


def live_search(queries, counts):
    web = config.options("web_research")
    if web is None:
        return []
    hits = {}
    counts["web_searches"] += len(queries[: web.queries])
    for query in queries[: web.queries]:
        try:
            response = httpx.get(
                "http://search:8080/search",
                params={"q": query, "format": "json"},
                timeout=web.search_timeout_seconds,
            )
            response.raise_for_status()
            for item in response.json().get("results", [])[: web.hits_per_query]:
                hits.setdefault(
                    item["url"],
                    {"url": item["url"], "title": item["title"], "text": item.get("content", "")},
                )
        except httpx.HTTPError:
            pass
    return list(hits.values())[: web.queries * web.hits_per_query]


async def run(payload, backend, deadline=None):
    snap = config.current()
    profile = config.profile()
    limits = snap.settings.limits
    started = time.monotonic()
    trace = {
        "version": "tools-v2",
        "config_version": snap.version,
        "profile": profile.id,
        "available_plugins": list(config.active_plugins()),
        "plugins": [],
        "id": uuid.uuid4().hex,
        "limits": {
            "planning_calls": 3,
            "generation_calls": limits.generation_calls,
            "index_searches": limits.queries + limits.followup_queries,
            "repository_reads": max(
                limits.repository_reads,
                (config.options("terraform") or config.Terraform()).resources
                + (config.options("terraform") or config.Terraform()).data_sources,
            ),
            "deadline_seconds": snap.settings.runtime.deadline_seconds,
        },
        "counts": {
            k: 0
            for k in (
                "planning_calls",
                "generation_calls",
                "index_searches",
                "repository_searches",
                "repository_reads",
                "web_searches",
                "live_document_reads",
                "validation_calls",
                "pim_lookups",
            )
        },
        "sources": [],
    }
    counts = trace["counts"]
    trace["input_messages"] = [
        {"role": m.get("role"), "chars": len(text(m)), "document_context": "<context>" in text(m)}
        for m in payload.get("messages", [])
    ]
    messages = conversation(payload.get("messages", []), limits.history_turns)
    latest = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    async with httpx.AsyncClient(timeout=snap.settings.runtime.upstream_timeout_seconds) as client:
        await report("planning")
        from attachments import references

        image_count = len(references(payload.get("messages", []), limits.history_turns))
        trace["reference_image_count"] = image_count
        route = await reference_edit(client, messages, image_count, trace)
        if route is None:
            counts["planning_calls"] += 1
            raw, _ = await llm(
                client,
                planning_messages(messages, image_count),
                stage="planning",
                schema={
                    **Route.model_json_schema(),
                    "required": [*Route.model_json_schema()["required"], "quote_view", "language"],
                },
            )
            route = Route.model_validate_json(raw)
        plugins, source_ids, rejected = selection(route)
        trace["limits"]["repository_reads"] = (
            (config.options("terraform") or config.Terraform()).resources
            + (config.options("terraform") or config.Terraform()).data_sources
            if route.task == "terraform"
            else limits.repository_reads
        )
        trace.update(
            route=route.model_dump(),
            plugins=plugins,
            selected_sources=source_ids,
            rejected_tools=rejected,
            question=route.question,
        )
        if route.task == "media":
            if deadline:
                deadline.reschedule(
                    asyncio.get_running_loop().time() + snap.settings.runtime.media_deadline_seconds
                )
            from media_client import generate
            from media_prepare import prepare

            # The narrow edit classifier already supplied an executable change
            # instruction. Re-preparing it as a complete scene can lose details
            # that exist only in the reference pixels.
            if not trace.get("reference_edit_requested"):
                if snap.texts.get("media_prepare"):
                    counts["planning_calls"] += sum(item.kind != "analysis" for item in route.media)
                route = await prepare(client, route, messages, trace=trace)
            if snap.texts.get("image_plan"):
                from image_planning import prepare as prepare_image_plan

                for item in route.media:
                    if item.kind == "image":
                        item._image_plan = await prepare_image_plan(
                            client,
                            item,
                            messages,
                            references(payload.get("messages", []), limits.history_turns),
                            backend.TOKEN,
                            trace,
                        )
            # Preparation can add requested speech/music to a video. Select the
            # final components against the profile before restricting this turn.
            plugins, source_ids, rejected = selection(route)
            trace.update(
                route=route.model_dump(),
                plugins=plugins,
                selected_sources=source_ids,
                rejected_tools=rejected,
            )
            with config.select(plugins, source_ids):
                return await generate(payload, route, trace, backend)
        with config.select(plugins, source_ids):
            if route.task == "terraform" and not config.capability("terraform"):
                return response(
                    payload, "The Terraform extension is disabled for this profile.", trace
                )
            return await execute(payload, backend, client, route, trace, messages, latest, started)


async def execute(payload, backend, client, route, trace, messages, latest, started):
    snap = config.current()
    profile = config.profile()
    limits = snap.settings.limits
    tf = config.options("terraform") or config.Terraform()
    counts = trace["counts"]
    question = route.question
    if (
        (route.quote or route.task == "quotation")
        and "pim" in config.sources()
        and snap.texts.get("quotation")
    ):
        from quotation import run as quote

        backend.log.info("Quotation input metadata: %s", json.dumps(trace["input_messages"]))
        content = await quote(
            client,
            backend,
            messages,
            trace,
            snap.texts["quotation"],
            view=route.quote_view,
            language=route.language,
        )
        return response(payload, content, trace)
    is_code = route.task == "terraform"
    source = route.sources[0] if route.sources else None
    previous = (
        next(
            (
                m["content"]
                for m in reversed(messages[:-1])
                if m["role"] == "assistant" and code_from(m["content"])
            ),
            "",
        )
        if route.uses_history
        else ""
    )
    previous_code = code_from(previous) if previous else None
    plan = {
        "question": question,
        "code": is_code,
        "source": source,
        "queries": [q.query for q in route.queries],
        "web": bool(route.web_queries),
        "mode": "create",
    }
    if is_code:
        counts["planning_calls"] += 1
        plugin = config.capability("terraform")
        plan_prompt = (
            config.render(
                snap.plugin_texts[plugin.id + ":planning"],
                resource_limit=tf.resources,
                data_limit=tf.data_sources,
                query_limit=limits.queries,
                source_ids=", ".join(config.sources()),
            )
            + "\nCATALOG:\n"
            + json.dumps(CATALOG, separators=(",", ":"))
        )
        raw, _ = await llm(
            client,
            [
                {"role": "system", "content": plan_prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "task": question,
                            "requirements": route.requirements,
                            "previous_code": previous_code,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            stage="planning",
        )
        plan = json.loads(raw)
        plan.update(question=question, code=True, web=bool(route.web_queries))
    trace["plan"] = plan
    editing = is_code and plan.get("mode") == "edit" and previous_code is not None
    if editing:
        for kind, plural in [("resource", "resources"), ("data", "data")]:
            inherited = re.findall(r"\b" + kind + r'\s+"(stackit_[^"]+)"', previous_code)
            plan[plural] = list(dict.fromkeys([*inherited, *plan.get(plural, [])]))
    results = []
    queries = [str(q)[:220] for q in plan.get("queries", []) if isinstance(q, str)][
        : limits.queries
    ] or [question[:220]]
    if config.sources():
        await report("retrieval")
    if is_code:
        plan["resources"] = related_resources(plan.get("resources", []))
        root = backend.DATA / "repos" / backend.REPOS[tf.repository_source]
        selected = []
        beta = []
        for kind, key, folder, limit in [
            ("resources", "resource_schemas", "resources", tf.resources),
            ("data", "data_source_schemas", "data-sources", tf.data_sources),
        ]:
            for name in list(dict.fromkeys(plan.get(kind, [])))[:limit]:
                if name not in PROVIDER[key]:
                    continue
                selected.append(
                    (
                        ("resource" if kind == "resources" else "data") + " " + name,
                        PROVIDER[key][name],
                    )
                )
                file = root / "docs" / folder / (name.removeprefix("stackit_") + ".md")
                if file.exists():
                    item = await asyncio.to_thread(
                        backend.repo_file,
                        tf.repository_source,
                        str(file.relative_to(root)),
                        1,
                        tf.read_lines,
                        "Bearer " + backend.TOKEN,
                    )
                    item.update(
                        title=str(file.relative_to(root)),
                        text=item.pop("content")[: tf.excerpt_chars],
                    )
                    results.append(item)
                    if re.search(
                        r"(?:datasource|resource|data source) is in beta", item["text"], re.I
                    ):
                        beta.append(name)
        counts["repository_reads"] = len(results)
        evidence = (
            "ACTUAL INSTALLED PROVIDER SCHEMA 0.123.0. These are grammar references, not a deployable example. <type> means supply an expression of that type. REQUIRED must be configured. READ-ONLY may only be referenced. Objects use = { } and lists of objects = [{ }]. Provider arguments listed below are exhaustive.\nprovider stackit:\n"
            + schema_text(PROVIDER["provider"]["block"])
            + "\n"
            + "\n".join(name + ":\n" + schema_text(s["block"]) for name, s in selected)
        )
        if beta:
            evidence += (
                "\nBETA prerequisite for "
                + ", ".join(beta)
                + ": set provider stackit enable_beta_resources = true.\n"
            )
        for query in queries:
            if "docs" not in config.sources():
                break
            try:
                dense = await client.get(
                    "http://semantic:8091/search",
                    params={"q": query, "limit": 1, "source": "docs"},
                    headers={"Authorization": "Bearer " + backend.TOKEN},
                    timeout=10,
                )
                dense.raise_for_status()
                for hit in dense.json():
                    if hit["score"] < 0.35:
                        continue
                    with backend.db() as db:
                        row = db.execute(
                            "SELECT source,url,title,revision,fetched,body FROM documents WHERE id=?",
                            (hit["id"],),
                        ).fetchone()
                    if (
                        row
                        and row[0] in config.sources()
                        and config.sources()[row[0]].accepts(row[1])
                    ):
                        results.append(
                            dict(
                                zip(["source", "url", "title", "revision", "fetched", "text"], row)
                            )
                        )
            except httpx.HTTPError:
                pass
        counts["index_searches"] = len(queries) if "docs" in config.sources() else 0

    else:
        evidence = ""
        research = Evidence(backend, trace)
        cpu = backend.cpu_filter(question)
        # Structured PIM values are only read when the router selected PIM.
        structured_cpu = cpu and "pim" in config.sources() and route.format == "prose"
        if structured_cpu:
            counts["pim_lookups"] += 1
            research.add(
                [
                    {
                        "source": "pim",
                        "title": "PIM: structured vCPU filter",
                        "url": "https://pim.api.stackit.cloud/v2/skus",
                        "text": json.dumps(
                            backend.flavor_catalog(cpu), ensure_ascii=False, separators=(",", ":")
                        ),
                        "structured_catalog": True,
                    }
                ]
            )
        else:
            if config.sources() and snap.texts.get("research_plan"):
                await research.bootstrap()
                await report("planning")
                counts["planning_calls"] += 1
                prompt = config.render(snap.texts["research_plan"], query_limit=limits.queries)
                raw, _ = await llm(
                    client,
                    [
                        {"role": "system", "content": prompt},
                        {
                            "role": "user",
                            "content": json.dumps(
                                {
                                    "task": question,
                                    "latest_request": latest,
                                    "output_format": route.format,
                                    "sources": list(config.sources()),
                                    "entrypoints": research.envelope(),
                                },
                                ensure_ascii=False,
                            ),
                        },
                    ],
                    stage="planning",
                )
                research_plan = json.loads(raw)
                trace["research_plan"] = research_plan
                route.requirements = [
                    str(x)[:1000] for x in research_plan.get("requirements", route.requirements)
                ][:16]
                await report("retrieval")
                await research.search(
                    research_plan.get("queries", []), limits.queries, read_matches=True
                )
            else:
                await research.search(route.queries, limits.queries)
        if (
            config.sources()
            and not structured_cpu
            and limits.evidence_review
            and snap.texts.get("research")
        ):
            await report("planning")
            counts["planning_calls"] += 1
            review_prompt = config.render(
                snap.texts["research"],
                query_limit=limits.followup_queries,
                read_limit=limits.repository_reads,
            )
            review_context = {
                "task": question,
                "format": route.format,
                "requirements": route.requirements,
                "selected_sources": list(config.sources()),
                "selected_plugins": list(config.active_plugins()),
                **research.envelope(),
            }
            raw, _ = await llm(
                client,
                [
                    {"role": "system", "content": review_prompt},
                    {"role": "user", "content": json.dumps(review_context, ensure_ascii=False)},
                ],
                stage="planning",
            )
            review = json.loads(raw)
            trace["coverage_review"] = review.get("coverage", [])[:16]
            await report("retrieval")
            await research.read(review.get("reads", []))
            await research.search(
                review.get("queries", []), limits.followup_queries, read_matches=True
            )
        results = research.results
    if plan.get("web") and config.capability("web_research"):
        await report("web")
        # Existing primary-source reader performs one finite search batch,
        # then at most three framework and five external live reads.
        # Deduplicate before choosing primary documents; reuse planned
        # queries for all discovery, with no extra model rewriting.
        results = list({r["url"]: r for r in results}.values())
        results, research = await asyncio.to_thread(
            backend.primary_research,
            question,
            results,
            backend.fetch,
            backend.extract,
            lambda q, src=None, limit=6: [],
            lambda q, **kw: live_search(route.web_queries, counts),
            True,
        )
        trace["web"] = research
        counts["live_document_reads"] = len(research.get("requests", [])) if research else 0
    trace["retrieval_ranking"] = list(
        {
            json.dumps(r["ranking"], sort_keys=True): r["ranking"]
            for r in results
            if r.get("ranking")
        }.values()
    )
    unique = {}
    for r in results:
        unique.setdefault(r["url"], r)
    results = list(unique.values())[: limits.final_sources]
    trace["sources"] = [
        {
            "url": r["url"],
            "title": r.get("title"),
            "revision": r.get("revision"),
            "accessed_at": r.get("accessed_at"),
            "passage": r.get("passage"),
        }
        for r in results
    ]
    if results:
        await report("evidence", count=len(results))
    per_source = 6500 if is_code else 4000
    evidence += "\nSOURCES:\n" + "\n\n".join(
        json.dumps(
            {k: r.get(k) for k in ("title", "url", "revision", "accessed_at")}, ensure_ascii=False
        )
        + "\n"
        + r.get("text", "")[
            : (
                18000
                if r.get("structured_catalog")
                else (
                    tf.docs_excerpt_chars
                    if is_code and r.get("source") == "docs"
                    else (tf.repository_excerpt_chars if is_code else per_source)
                )
            )
        ]
        for r in results
    )
    edit_context = config.render(snap.texts["edit"], previous_code=previous_code) if editing else ""
    context = {
        "resolved_task": question,
        "output_format": route.format,
        "requirements": route.requirements,
        "selected_plugins": list(config.active_plugins()),
        "unavailable_tools": trace.get("rejected_tools", []),
        "coverage_review": trace.get("coverage_review", []),
    }
    generation = [
        {
            "role": "system",
            "content": answer_policy()
            + "\nTASK PLAN (fallible planning aid):\n"
            + json.dumps(context, ensure_ascii=False)
            + "\n"
            + evidence,
        }
    ]
    if route.uses_history:
        generation.extend(messages[:-1])
    generation.append({"role": "user", "content": latest + "\n" + edit_context})
    await report("generating")
    counts["generation_calls"] = 1
    try:
        answer, result = await llm(client, generation, code=is_code)
    except httpx.ReadTimeout:
        answer = ""
    if not answer and limits.generation_calls > 1:
        counts["generation_calls"] = 2
        answer, result = await llm(client, generation, stage="fallback", code=is_code)
    if not answer:
        raise ValueError("Model returned no visible answer")
    validation = None
    trace["validation_attempts"] = []
    if is_code:
        for attempt in range(limits.generation_calls):
            code = code_from(answer)
            if code:
                await report("validating")
                checked = await client.post(
                    "http://validator:8092/validate", json={"code": code, "beta_types": beta}
                )
                checked.raise_for_status()
                validation = checked.json()
                counts["validation_calls"] = attempt + 1
                normalized = validation.pop("normalized_code", None)
                if normalized:
                    answer = re.sub(
                        r"(```(?:hcl|terraform|tf)\s*\n).*?```",
                        lambda m: m.group(1) + normalized + "```",
                        answer,
                        count=1,
                        flags=re.S | re.I,
                    )
            else:
                validation = {
                    "valid": False,
                    "diagnostics": [
                        {"summary": "Return exactly one complete fenced hcl code block."}
                    ],
                }
            trace["validation_attempts"].append(validation)
            if validation["valid"] and not validation.get("warning_count"):
                break
            if attempt == 0 and counts["generation_calls"] < limits.generation_calls:
                await report("repairing")
                counts["generation_calls"] = 2
                answer, result = await llm(
                    client,
                    generation
                    + [
                        {"role": "assistant", "content": answer},
                        {
                            "role": "user",
                            "content": config.render(
                                snap.texts["repair"],
                                diagnostics=json.dumps(validation, ensure_ascii=False)[:10000],
                            ),
                        },
                    ],
                    stage="repair",
                    code=True,
                )
            elif attempt == 0:
                break
        if validation["valid"] and not validation.get("warning_count"):
            answer += "\n\nValidation: `tofu validate` succeeded with STACKIT provider 0.123.0. No deployment was performed; permissions, capacity and runtime behavior were not checked."
        else:
            summaries = "; ".join(
                str(d.get("summary", ""))[:400] for d in validation.get("diagnostics", [])[:3]
            )
            answer = (
                "**Draft — OpenTofu validation reported errors or warnings.** "
                + summaries
                + "\n\n"
                + answer
            )
    # Citation footer is assembled solely from documents actually read.
    if results:
        answer += "\n\nSources consulted:\n" + "\n".join(
            "- ["
            + r.get("title", r["url"]).replace("[", "").replace("]", "")
            + "]("
            + r["url"]
            + ")"
            for r in results[:12]
        )
    trace.update(elapsed_seconds=round(time.monotonic() - started, 2), validation=validation)
    backend.log.info("Bounded turn %s", json.dumps(trace, ensure_ascii=False))
    with (backend.DATA / "bounded-turns.jsonl").open("a") as f:
        f.write(json.dumps(trace, ensure_ascii=False) + "\n")
    result["choices"] = [
        {"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}
    ]
    result.update(model=profile.id, research_trace=trace)
    return deliver(payload, result)


def deliver(payload, result):
    if payload.get("stream"):
        return StreamingResponse(iter(as_sse(result)), media_type="text/event-stream")
    return JSONResponse(result)


def response(payload, content, trace):
    answer = {
        "id": "answer-" + uuid.uuid4().hex,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": payload["model"],
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "research_trace": trace,
    }
    return deliver(payload, answer)


async def _complete(payload, backend, snapshot=None):
    snap = snapshot or config.current()
    with config.bind(snap, payload["model"]):
        try:
            async with asyncio.timeout(snap.settings.runtime.deadline_seconds) as deadline:
                return await run(payload, backend, deadline)
        except Exception as exc:
            backend.log.exception("Bounded assistant turn failed")
            message = (
                "The request could not be completed within the available processing time ("
                + type(exc).__name__
                + "). Please try again. No cloud resources were changed."
            )
            return response(
                payload,
                message,
                {
                    "version": "tools-v2",
                    "config_version": snap.version,
                    "profile": payload["model"],
                    "error": type(exc).__name__,
                },
            )


async def complete(payload, backend, snapshot=None):
    snap = snapshot or config.current()
    if payload.get("stream") and snap.settings.progress.enabled:
        return progress_stream(payload, backend, snap, _complete)
    return await _complete(payload, backend, snap)
