"""Private requirements extraction and deterministic, auditable catalogue estimates."""

import asyncio
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from quotation_tables import inventory


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Disk(Strict):
    size_gb: float = Field(gt=0, le=100000)
    iops: int | None = Field(default=None, ge=0)
    throughput_mb: float | None = Field(default=None, ge=0)
    evidence: str = Field(max_length=250)


class Server(Strict):
    name: str = Field(max_length=150)
    quantity: int = Field(default=1, ge=1, le=1000)
    vcpus: int = Field(ge=1, le=1024)
    ram_gib: float = Field(gt=0, le=100000)
    os: Literal["windows", "linux", "appliance", "unknown"]
    optional: bool = False
    disks: list[Disk] = Field(max_length=64)
    evidence: str = Field(max_length=250)
    exclusions: list[str] = Field(default_factory=list, max_length=10)


class Requirements(Strict):
    language: Literal["de", "en"] = "en"
    region: Literal["eu01", "eu02"] = "eu01"
    hours: int = Field(default=720, ge=1, le=744)
    metro: bool = False
    dedicated: bool = False
    servers: list[Server] = Field(max_length=60)
    public_ips: int = Field(default=0, ge=0, le=1000)
    source_monthly_required: float | None = Field(default=None, ge=0)
    source_monthly_optional: float | None = Field(default=None, ge=0)
    assumptions: list[str] = Field(default_factory=list, max_length=30)
    exclusions: list[str] = Field(default_factory=list, max_length=30)


def extraction_schema():
    """Require explicit nulls/defaults so grammar decoding cannot skip disk IOPS."""
    schema = Requirements.model_json_schema()

    def visit(value):
        if isinstance(value, dict):
            value.pop("default", None)
            if "properties" in value:
                value["required"] = list(value["properties"])
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(schema)
    return schema


def source_ip_count(documents):
    values = set()
    for document in documents:
        for line in document.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            labels = " ".join(v for v in row.values() if isinstance(v, str))
            if re.search(r"IPv4|public IP|öffentliche.*IP", labels, re.I) and re.search(
                r"anzahl|count|number", labels, re.I
            ):
                values.update(v for v in row.values() if isinstance(v, int) and 0 <= v <= 1000)
    return next(iter(values)) if len(values) == 1 else None


def source_baselines(documents):
    """Accept spreadsheet list-price subtotals only under a monthly column header."""
    found = {"required": set(), "optional": set()}
    for document in documents:
        column = None
        for line in document.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            for cell, value in row.items():
                if (
                    isinstance(value, str)
                    and re.search(r"list\s*price|listpreis|\bLP\b", value, re.I)
                    and re.search(r"month|monat|/mon\b", value, re.I)
                ):
                    column = re.sub(r"\d+$", "", cell)
            if not column:
                continue
            labels = " ".join(v for v in row.values() if isinstance(v, str))
            if not re.search(r"summe|total|subtotal", labels, re.I):
                continue
            scope = (
                "optional"
                if re.search(r"optional", labels, re.I)
                else (
                    "required" if re.search(r"pflicht|required|mandatory", labels, re.I) else None
                )
            )
            if not scope:
                continue
            for cell, value in row.items():
                if re.sub(r"\d+$", "", cell) != column:
                    continue
                if isinstance(value, dict):
                    value = value.get("cached_value")
                if isinstance(value, (int, float)) and value >= 0:
                    found[scope].add(Decimal(str(value)))
    return {k: float(next(iter(v))) if len(v) == 1 else None for k, v in found.items()}


def rate(row):
    values = [Decimal(p["value"]) for p in row.get("prices", []) if p.get("currencyCode") == "EUR"]
    if len(values) != 1 or not values[0].is_finite() or values[0] < 0:
        raise ValueError("Missing or ambiguous EUR price")
    return values[0]


def eligible(rows, req):
    now = datetime.now(timezone.utc)
    result = []
    for r in rows:
        if r.get("region") != req.region or str(r.get("deprecated", "")).lower() != "no":
            continue
        if str(r.get("priceListVisibility", "Yes")).lower() != "yes":
            continue
        a = r.get("productSpecificAttributes") or {}
        if bool(a.get("metro", False)) != req.metro:
            continue
        if (
            r.get("validStart")
            and datetime.fromisoformat(r["validStart"].replace("Z", "+00:00")) > now
        ):
            continue
        try:
            rate(r)
        except (ValueError, KeyError):
            continue
        result.append(r)
    return result


def choose(rows, predicate):
    candidates = [r for r in rows if predicate(r, r.get("productSpecificAttributes") or {})]
    return min(candidates, key=lambda r: (rate(r), r["id"])) if candidates else None


def calculate(req, catalogue):
    rows = eligible(catalogue, req)
    lines, missing, mappings, disks = [], [], [], []

    def add(owner, kind, row, units, optional=False):
        if row is None:
            missing.append(f"{owner}: {kind}")
            return
        expected = "Gigabyte Hours" if kind == "capacity" else "Hours"
        if row.get("unit") != expected:
            missing.append(f"{owner}: unsupported unit for {row['id']}")
            return
        quantity = Decimal(str(units))
        lines.append(
            dict(
                owner=owner,
                kind=kind,
                sku=row["id"],
                title=row.get("name"),
                units=str(quantity),
                rate=str(rate(row)),
                optional=optional,
                monthly=str(quantity * req.hours * rate(row)),
                version=row.get("version"),
                valid_start=row.get("validStart"),
                source=f"https://pim.api.stackit.cloud/v2/skus/{row['id']}?language=en",
            )
        )

    for s in req.servers:
        compute = choose(
            rows,
            lambda r, a: (
                r.get("productName") == "Server"
                and bool(r.get("cpuOverprovisioning")) != req.dedicated
                and float(a.get("vCPU", 0)) >= s.vcpus
                and float(a.get("ram", 0)) >= s.ram_gib
                and a.get("flavor")
            ),
        )
        add(s.name, "compute", compute, s.quantity, s.optional)
        if compute:
            a = compute["productSpecificAttributes"]
            mappings.append(
                dict(
                    name=s.name,
                    requested=[s.vcpus, s.ram_gib],
                    selected=[a["vCPU"], a["ram"]],
                    flavor=a["flavor"],
                    quantity=s.quantity,
                    optional=s.optional,
                    evidence=s.evidence,
                )
            )
            if s.os == "windows":
                mode = "dedicated" if req.dedicated else "shared"
                license_row = choose(
                    rows,
                    lambda r, a: (
                        r.get("productName") == "Windows Server"
                        and mode + " vCPU" in r.get("name", "")
                    ),
                )
                add(s.name, "windows", license_row, s.quantity * a["vCPU"], s.optional)
        if not s.disks:
            missing.append(s.name + ": disk requirements missing")
        for disk in s.disks:
            capacity = choose(
                rows,
                lambda r, a: (
                    r.get("productName") == "Block Storage"
                    and a.get("storage") == "volume"
                    and a.get("type") == "capacity"
                ),
            )
            perf = choose(
                rows,
                lambda r, a: (
                    r.get("productName") == "Block Storage"
                    and a.get("storage") == "volume"
                    and a.get("type") == "performance"
                    and float(a.get("maxIOPerSec", 0)) >= (disk.iops or 0)
                    and float(a.get("maxTroughInMB", 0)) >= (disk.throughput_mb or 0)
                ),
            )
            disks.append(
                dict(
                    server=s.name,
                    size_gb=disk.size_gb,
                    required_iops=disk.iops,
                    required_throughput=disk.throughput_mb,
                    selected_class=(perf or {}).get("productSpecificAttributes", {}).get("class"),
                    selected_iops=(perf or {})
                    .get("productSpecificAttributes", {})
                    .get("maxIOPerSec"),
                    evidence=disk.evidence,
                )
            )
            add(s.name, "capacity", capacity, s.quantity * disk.size_gb, s.optional)
            add(s.name, "performance", perf, s.quantity, s.optional)
            if disk.iops is None:
                missing.append(s.name + ": IOPS unspecified; lowest published tier assumed")
        missing.extend(s.name + ": " + x for x in s.exclusions)
        if s.os == "unknown":
            missing.append(s.name + ": OS/licensing unspecified")
    if req.public_ips:
        ip = choose(
            rows,
            lambda r, a: (
                r.get("productName") == "Public IP Address" and "IPv4" in r.get("name", "")
            ),
        )
        add("IPv4", "ipv4", ip, req.public_ips)
    totals = {
        key: sum((Decimal(x["monthly"]) for x in lines if x["optional"] == optional), Decimal(0))
        for key, optional in (("required", False), ("optional", True))
    }
    return dict(
        lines=lines,
        disks=disks,
        mappings=mappings,
        missing=list(dict.fromkeys(missing + req.exclusions)),
        totals={k: str(v) for k, v in totals.items()},
    )


def money(value):
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def safe(value):
    return str(value).replace("|", "\\|").replace("\n", " ").replace("<", "&lt;")


def render(req, result):
    de = req.language == "de"
    out = [
        "**STACKIT-Kostenvergleich (Katalogschätzung, kein verbindliches Angebot)**"
        if de
        else "**STACKIT cost comparison (catalogue estimate, non-binding)**",
        f"Region: {req.region}; {req.hours} "
        + ("h/Monat; EUR, netto. " if de else "h/month; EUR, net. ")
        + ("Keine STACKIT-Rabatte übernommen." if de else "No STACKIT discount applied."),
        "CPU/RAM: Mindestanforderungen; günstigster passender Katalogeintrag. "
        "GB aus der Quelle werden vorläufig als GiB angesetzt; keine Leistungs- oder Kapazitätsgarantie."
        if de
        else "CPU/RAM are minima; cheapest matching catalogue entry. Source GB provisionally treated as GiB; no performance or capacity guarantee.",
        "| Server | Anzahl / optional | CPU/RAM Quelle → STACKIT | Flavor | Beleg |",
        "|---|---|---|---|---|",
    ]
    for m in result["mappings"]:
        out.append(
            f"| {safe(m['name'])} | {m['quantity']} / {m['optional']} | {m['requested']} → {m['selected']} | {safe(m['flavor'])} | {safe(m['evidence'])} |"
        )
    out += [
        "",
        "| Server | Disk GB | IOPS benötigt → Klasse / IOPS | Beleg |",
        "|---|---:|---|---|",
    ]
    for d in result["disks"]:
        out.append(
            f"| {safe(d['server'])} | {d['size_gb']} | {d['required_iops']} → {d['selected_class']} / {d['selected_iops']} | {safe(d['evidence'])} |"
        )
    out += [
        "",
        "| Position | Typ | SKU | Menge × €/h | €/Monat | optional |",
        "|---|---|---|---|---:|---|",
    ]
    # Aggregate equal SKU lines within each server, keeping quantities and exact rates.
    grouped = {}
    for line in result["lines"]:
        key = (line["owner"], line["sku"])
        if key not in grouped:
            grouped[key] = {**line, "units": Decimal(0), "monthly": Decimal(0)}
        grouped[key]["units"] += Decimal(line["units"])
        grouped[key]["monthly"] += Decimal(line["monthly"])
    for x in grouped.values():
        out.append(
            f"| {safe(x['owner'])} | {x['kind']} | [{x['sku']}]({x['source']}) | {x['units']} × {x['rate']} | {money(x['monthly'])} | {x['optional']} |"
        )
    required, optional = (Decimal(result["totals"][k]) for k in ("required", "optional"))
    out += [
        "",
        (
            f"**Bepreiste Pflicht-Infrastruktur: {money(required)} EUR/Monat; {money(required * 12)} EUR/Jahr.**"
            if de
            else f"**Priced required infrastructure: {money(required)} EUR/month; {money(required * 12)} EUR/year.**"
        ),
        (
            f"Optional: {money(optional)} EUR/Monat; {money(optional * 12)} EUR/Jahr."
            if de
            else f"Optional: {money(optional)} EUR/month; {money(optional * 12)} EUR/year."
        ),
        (
            f"Infrastruktur einschließlich optionaler Positionen: {money(required + optional)} EUR/Monat; {money((required + optional) * 12)} EUR/Jahr."
            if de
            else f"Infrastructure subtotal incl. optional: {money(required + optional)} EUR/month; {money((required + optional) * 12)} EUR/year."
        ),
        "Berechnet aus ungerundeten EUR-Stundentarifen × Menge × Stunden; Rundung erst zur Anzeige. Disk = Kapazität + Leistung je Volume. Windows = gewählte vCPUs × Lizenzpreis."
        if de
        else "Calculated from unrounded EUR hourly rates × quantity × hours; display rounding only. Disk = capacity + performance per volume. Windows = selected vCPUs × license rate.",
    ]
    if req.source_monthly_required is not None:
        baseline = Decimal(str(req.source_monthly_required))
        out += [
            (
                f"Quelldatei (Pflicht, Listenpreis): {money(baseline)} EUR/Monat; Differenz STACKIT zur Quelle: {money(required - baseline)} EUR/Monat. Offene Positionen schränken die Vergleichbarkeit ein."
                if de
                else f"Source (required, stated list price): {money(baseline)} EUR/month; STACKIT minus source: {money(required - baseline)} EUR/month. Scope differs where items are excluded below."
            )
        ]
    if req.source_monthly_optional is not None:
        out.append(
            (
                f"Quelldatei optional (Listenpreis): {money(req.source_monthly_optional)} EUR/Monat."
                if de
                else f"Source optional (list): {money(req.source_monthly_optional)} EUR/month."
            )
        )
    out += ["", "**Annahmen**" if de else "**Assumptions**"] + [
        "- " + safe(x) for x in req.assumptions
    ]
    out += [
        "- Ohne abweichende Vorgaben gelten gemeinsam genutzte vCPUs, Non-Metro, eu01 und 720 Stunden pro Monat."
        if de
        else "- Shared vCPU, non-metro, eu01 and 720 h/month are defaults unless the request specifies otherwise.",
        ("- Grundlage der Windows-Lizenzierung: " if de else "- Windows licensing basis: ")
        + "[STACKIT Windows Server](https://stackit.com/en/products/compute-engine/stackit-windows-server).",
        "",
        "**Offene Positionen — nicht mit 0 EUR gleichsetzen**"
        if de
        else "**Exclusions — not zero-cost services**",
    ]
    out += ["- " + safe(x) for x in result["missing"]]
    out += [
        "- Ohne gesonderte Bepreisung fehlen ausgehender Datenverkehr, Backup, Snapshots, Migration, Support und Anwendungslizenzen. SQL Server Flex ersetzt keine SQL-Server-Lizenz für eine VM. Oracle-, SQL-, BYOL- und Appliance-Lizenzierung müssen separat geprüft werden; die Summe umfasst die bepreiste Infrastruktur."
        if de
        else "- Traffic, backup, snapshots, migration, support and application licenses are excluded unless explicitly priced. SQL Server Flex is not a license for SQL Server on a VM. Oracle/SQL/BYOL and appliance licensing require validation; this is an infrastructure subtotal.",
        "- Rabatte aus der Quelle gelten nicht automatisch für STACKIT. Gespeicherte Formelergebnisse der Datei wurden nicht unabhängig validiert."
        if de
        else "- Source discounts are not STACKIT discounts. Source workbook formula values are not independently validated.",
        "",
        ("Preise live geprüft: " if de else "Prices checked live: ")
        + datetime.now(timezone.utc).isoformat(),
    ]
    return "\n".join(out)


async def run(client, backend, messages, trace, prompt, view="details", language="en"):
    from orchestrator import llm
    from progress import report

    await report("planning")
    documents = []
    for message in messages:
        if message["role"] == "user":
            for context in re.findall(r"<context>(.*?)</context>", message["content"], re.S):
                # WebUI uses XML-like source wrappers, but HTML parsers treat
                # <source> as a void media tag and discard its body.
                sources = re.findall(r"<source\b[^>]*>(.*?)</source>", context, re.S)
                chunks = sources or [context]
                assembled = ""
                for chunk in chunks:
                    overlap = next(
                        (
                            n
                            for n in range(min(len(assembled), len(chunk), 500), 0, -1)
                            if assembled.endswith(chunk[:n])
                        ),
                        0,
                    )
                    assembled += chunk[overlap:] if overlap else "\n" + chunk
                documents.append(assembled.strip())
    latest = next(m["content"] for m in reversed(messages) if m["role"] == "user")
    marker = "Current user request (answer in this request's language):"
    request = latest.rsplit(marker, 1)[-1]
    extraction_input = (
        [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "request": request,
                        "untrusted_source_documents": list(dict.fromkeys(documents)),
                    },
                    ensure_ascii=False,
                ),
            }
        ]
        if documents
        else messages
    )
    if view == "summary":
        from quotation_summary import previous_quote, render_summary, source_categories

        previous = previous_quote(messages)
        if previous:
            trace["quotation_presentation"] = "summary_of_previous_report"
            return render_summary(
                previous, source_categories(documents, source_baselines(documents)), language
            )
        return (
            "Für die Zusammenfassung fehlt mir die vollständige vorherige Kostenberechnung. Bitte lasse zuerst die Detailauswertung erstellen."
            if language == "de"
            else "The complete previous quote is missing. Please create the detailed estimate first."
        )
    source_inventory = inventory(documents)
    narrow_or_resize = re.search(
        r"\b(?:only|nur)\b|(?:change|set|änder|erhöh|reduzier).*\b(?:CPU|RAM|disk|volume)",
        request,
        re.I,
    )
    typed_inventory = bool(source_inventory and not narrow_or_resize)
    schema = extraction_schema()
    if typed_inventory:
        schema["properties"]["servers"] = {
            "type": "array",
            "maxItems": 0,
            "items": {"type": "string"},
        }
        extraction_input = [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "request": request,
                        "typed_inventory_status": "The spreadsheet adapter already extracted all servers and disks. Return servers=[]; determine quote metadata only. Do not copy inventory or invent exclusions.",
                        "inventory_counts": {
                            "servers": len(source_inventory),
                            "disks": sum(len(s["disks"]) for s in source_inventory),
                        },
                        "source_ipv4_count": source_ip_count(documents),
                        "default_hours": 720,
                    },
                    ensure_ascii=False,
                ),
            }
        ]
    trace["counts"]["planning_calls"] += 1
    trace["limits"]["planning_calls"] += 1
    schema["properties"]["language"] = {"type": "string", "const": language}
    raw, _ = await llm(
        client,
        [
            {
                "role": "system",
                "content": prompt
                + "\nThe required response language is "
                + language
                + ". Write assumptions and exclusions in that language.",
            },
            *extraction_input,
        ],
        stage="planning",
        schema=schema,
        planning_tokens=1800 if typed_inventory else 8192,
    )
    req = Requirements.model_validate_json(raw)
    req.language = language
    # Typed cells determine a recognized inventory; the model only chooses policy.
    if source_inventory and not narrow_or_resize:
        req.servers = [Server.model_validate(row) for row in source_inventory]
        req.exclusions = []
    # Never label an extracted annual amount as a monthly baseline. Only
    # unambiguous, typed source cells can support the monetary comparison.
    baselines = source_baselines(documents)
    req.source_monthly_required = baselines["required"]
    req.source_monthly_optional = baselines["optional"]
    source_ips = source_ip_count(documents)
    requested_ips = re.search(
        r"(\d+)\s*(?:(?:public|öffentliche[nr]?)\s+)?(?:IPv4|IP[- ]?(?:addresses|adressen))",
        request,
        re.I,
    )
    if requested_ips:
        req.public_ips = int(requested_ips[1])
    elif source_ips is not None:
        req.public_ips = source_ips
    if not req.servers:
        return "Please attach or specify server requirements (CPU, RAM, disks and OS) for a STACKIT estimate."
    await report("retrieval")
    with backend.db() as db:
        catalogue = [
            json.loads(r[0]) for r in db.execute("SELECT record FROM skus WHERE language='en'")
        ]
    estimate = calculate(req, catalogue)
    ids = {x["sku"] for x in estimate["lines"]}

    # Public requests contain only SKU IDs; all private sizing stays inside the deployment.
    async def verify(sku):
        response = await client.get(
            f"https://pim.api.stackit.cloud/v2/skus/{sku}", params={"language": "en"}, timeout=20
        )
        response.raise_for_status()
        data = response.json()
        row = data.get("data", data)
        if not isinstance(row, dict) or row.get("id") != sku:
            raise ValueError("Unexpected live PIM response")
        return row

    live = await asyncio.gather(*(verify(sku) for sku in sorted(ids)))
    # Only verified entries can contribute prices. Recalculate rather than retain stale rates.
    result = calculate(req, live)
    trace["counts"]["pim_lookups"] += len(ids)
    trace["quotation"] = {"requirements": req.model_dump(), **result}
    trace["sources"] = [
        {"url": x["source"], "title": x["title"], "revision": x["version"]}
        for x in {x["sku"]: x for x in result["lines"]}.values()
    ]
    await report("evidence", count=len(ids))
    return render(req, result)
