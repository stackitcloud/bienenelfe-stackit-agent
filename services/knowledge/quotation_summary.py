"""Present existing quote arithmetic without executing a new pricing workflow."""

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from quotation_tables import inventory, records, value

KINDS = {
    "compute": "servers",
    "capacity": "storage",
    "performance": "storage",
    "windows": "licenses",
    "ipv4": "network",
}
CATEGORIES = ("servers", "storage", "licenses", "network")


def amount(number):
    return str(number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def previous_quote(messages):
    for message in reversed(messages):
        content = message["content"]
        if message["role"] != "assistant" or not content.startswith(
            ("**STACKIT cost comparison", "**STACKIT-Kostenvergleich")
        ):
            continue
        header = re.search(r"Region: (eu0[12]); (\d+) h/(?:month|Monat)", content)
        if not header:
            continue
        totals = {(c, optional): Decimal(0) for c in CATEGORIES for optional in (False, True)}
        found = False
        for line in content.splitlines():
            cells = [x.strip() for x in line.strip("|").split("|")]
            if not line.startswith("|") or len(cells) != 6 or cells[1] not in KINDS:
                continue
            if not re.fullmatch(
                r"\[ST-\d+\]\(https://pim.api.stackit.cloud/v2/skus/ST-\d+\?language=en\)", cells[2]
            ):
                continue
            try:
                units, rate = [Decimal(x.strip()) for x in cells[3].split("×")]
                if any(not x.is_finite() or x < 0 for x in (units, rate)):
                    return None
                if cells[5] not in ("True", "False"):
                    return None
                totals[KINDS[cells[1]], cells[5] == "True"] += units * rate * int(header[2])
                found = True
            except (ValueError, InvalidOperation):
                return None
        required = re.search(
            r"(?:Bepreiste Pflicht-Infrastruktur(?: / priced required infrastructure)?|Priced required infrastructure|Pflicht / required): ([0-9.]+) EUR/(?:month|Monat)",
            content,
            re.I,
        )
        optional = re.search(r"Optional: ([0-9.]+) EUR/(?:month|Monat)", content)
        # A partial history excerpt must never become a smaller apparent total.
        if found and required and optional:
            if any(
                amount(sum((totals[c, scope] for c in CATEGORIES), Decimal(0))) != match[1]
                for scope, match in ((False, required), (True, optional))
            ):
                return None
            return dict(region=header[1], hours=int(header[2]), totals=totals)
    return None


def source_categories(documents, baselines=None):
    source_inventory = inventory(documents)
    if not source_inventory:
        return None
    scopes = {s["name"]: s["optional"] for s in source_inventory}
    totals = {(c, optional): Decimal(0) for c in CATEGORIES for optional in (False, True)}
    seen, priced, network_seen = set(), set(), False
    for document in documents:
        columns, total_column, previous_sheet = {}, None, None
        for sheet, row in records(document):
            if sheet != previous_sheet:
                columns, total_column, previous_sheet = {}, None, sheet
            headers = {}
            for cell, label in row.items():
                if not isinstance(label, str) or not re.search(r"month|monat|/mon\b", label, re.I):
                    continue
                if not re.search(r"€|EUR", label, re.I):
                    continue
                category = None
                if re.search(r"windows|sql|licen[cs]|lizenz", label, re.I):
                    category = "licenses"
                elif re.search(r"storage|ssd|disk|volume", label, re.I):
                    category = "storage"
                elif re.search(r"cpu|ram|server|compute", label, re.I):
                    category = "servers"
                col = re.sub(r"\d+$", "", cell)
                if category:
                    headers[col] = category
                elif re.search(r"list\s*price|listpreis", label, re.I):
                    total_column = col
            if headers:
                columns = headers
                continue
            if not columns:
                continue
            labels = [v for v in row.values() if isinstance(v, str)]
            owner = next((v for v in labels if v in scopes), None)
            if owner and (sheet, owner) not in seen:
                seen.add((sheet, owner))
                optional = scopes[owner]
                for cell, raw in row.items():
                    category = columns.get(re.sub(r"\d+$", "", cell))
                    number = value(raw)
                    if category and isinstance(number, (int, float)):
                        totals[category, optional] += Decimal(str(number))
                        priced.add(owner)
            elif not network_seen and any(
                re.search(r"IPv4|public IP|öffentliche.*IP", v, re.I) for v in labels
            ):
                for cell, raw in row.items():
                    number = value(raw)
                    if re.sub(r"\d+$", "", cell) == total_column and isinstance(
                        number, (int, float)
                    ):
                        totals["network", False] += Decimal(str(number))
                        network_seen = True
    if priced != set(scopes):
        return None
    if baselines:
        for scope, optional in (("required", False), ("optional", True)):
            baseline = baselines.get(scope)
            if baseline is not None and abs(
                sum((totals[c, optional] for c in CATEGORIES), Decimal(0)) - Decimal(str(baseline))
            ) > Decimal("0.02"):
                return None
    return totals


def render_summary(quote, source, language):
    de = language == "de"
    labels = dict(
        servers="Server",
        storage="Storage",
        licenses="Lizenzen" if de else "Licenses",
        network="Netzwerk / IPv4" if de else "Network / IPv4",
    )
    out = [
        "**Kostenvergleich nach Kategorien**" if de else "**Cost comparison by category**",
        (
            f"Monatlich, netto in EUR; {quote['hours']} Stunden, Region {quote['region']}. Basis: vorherige Detailauswertung."
            if de
            else f"Monthly, net EUR; {quote['hours']} hours, region {quote['region']}. Based on the previous detailed quote."
        ),
        "| Kategorie | Quelle Pflicht | STACKIT Pflicht | Quelle optional | STACKIT optional |"
        if de
        else "| Category | Source required | STACKIT required | Source optional | STACKIT optional |",
        "|---|---:|---:|---:|---:|",
    ]
    for c in CATEGORIES:
        cells = []
        for optional in (False, True):
            cells.extend(
                [
                    amount(source[c, optional]) if source else ("offen" if de else "unknown"),
                    amount(quote["totals"][c, optional]) + ("*" if c == "licenses" else ""),
                ]
            )
        out.append("| " + labels[c] + " | " + " | ".join(cells) + " |")
    cells = []
    for optional in (False, True):
        cells.extend(
            [
                amount(sum((source[c, optional] for c in CATEGORIES), Decimal(0)))
                if source
                else "—",
                amount(sum((quote["totals"][c, optional] for c in CATEGORIES), Decimal(0))) + "*",
            ]
        )
    out += [
        "| **" + ("Summe" if de else "Total") + "** | " + " | ".join(cells) + " |",
        "",
        "*STACKIT-Lizenzen enthalten hier Windows. Datenbank- und Appliance-Lizenzen sind weiterhin offen; die Summen sind daher im Leistungsumfang eingeschränkt vergleichbar. Storage umfasst Kapazität und Leistung je Volume. Quellwerte sind gespeicherte Listenpreise aus der Datei; Rabatte wurden nicht auf STACKIT übertragen."
        if de
        else "*STACKIT licenses cover Windows here. Database and appliance licenses remain unpriced, so totals have different scopes. Storage includes volume capacity and performance. Source amounts are saved list prices from the file; source discounts are not applied to STACKIT.",
    ]
    if source is None:
        out.append(
            "Die Kategorien der Quelle konnten nicht eindeutig aus den Tabellen zugeordnet werden."
            if de
            else "Source category amounts could not be unambiguously mapped from the tables."
        )
    return "\n\n".join(out[:2]) + "\n\n" + "\n".join(out[2:])
