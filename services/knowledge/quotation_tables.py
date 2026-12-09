"""Read unambiguous typed spreadsheet tables without asking a model to copy numbers."""

import json
import re


def value(cell):
    return cell.get("cached_value") if isinstance(cell, dict) else cell


def column(row, pattern):
    hits = [
        re.sub(r"\d+$", "", k)
        for k, v in row.items()
        if isinstance(v, str) and re.search(pattern, v, re.I)
    ]
    return hits[0] if len(hits) == 1 else None


def records(document):
    sheet = ""
    for line in document.splitlines():
        if line.startswith("Worksheet:"):
            sheet = line
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and all(re.fullmatch(r"[A-Z]+\d+", k) for k in row):
            yield sheet, row


def inventory(documents):
    servers, volumes = {}, {}
    for document in documents:
        mode, columns, optional, previous_sheet = None, {}, False, None
        for sheet, row in records(document):
            if sheet != previous_sheet:
                mode, columns, optional = None, {}, False
                previous_sheet = sheet
            name = column(row, r"^(?:server|vm|name|instance|instanz)$")
            cpu = column(row, r"^(?:v?cpu|cores|kerne)(?:\s*\([^)]*\))?$")
            ram = column(row, r"^(?:ram|memory|arbeitsspeicher)(?:\s*\([^)]*\))?$")
            size = column(row, r"(?:size|größe|capacity|kapazität|ssd|storage).*\b(?:gb|gib)\b")
            iops = column(row, r"iops.*(?:required|requested|gefordert|bedarf)")
            if name and cpu and ram:
                mode = "servers"
                columns = dict(
                    name=name,
                    cpu=cpu,
                    ram=ram,
                    os=column(row, r"^(?:os|operating system|betriebssystem)$"),
                    count=column(row, r"^(?:quantity|count|anzahl)$"),
                )
                continue
            if name and size and iops:
                mode = "volumes"
                columns = dict(name=name, size=size, iops=iops)
                continue
            labels = " ".join(v for v in row.values() if isinstance(v, str))
            if mode == "servers" and re.search(
                r"optional.*(?:server|vm)|(?:server|vm).*optional", labels, re.I
            ):
                optional = True
            if mode == "servers" and re.search(
                r"pflicht|required.*(?:server|vm)|mandatory", labels, re.I
            ):
                optional = False
            numbers = {re.sub(r"\d+$", "", k): value(v) for k, v in row.items()}
            label = numbers.get(columns.get("name"))
            if not isinstance(label, str) or re.search(r"^sum|^total|^gesamt", label, re.I):
                continue
            evidence = sheet + " " + ", ".join(row)
            if mode == "servers":
                ncpu, nram = numbers.get(columns["cpu"]), numbers.get(columns["ram"])
                if not isinstance(ncpu, (int, float)) or not isinstance(nram, (int, float)):
                    continue
                if ncpu < 1 or nram <= 0:
                    continue
                os = str(numbers.get(columns.get("os"), "unknown"))
                os = (
                    "windows"
                    if re.search(r"^win", os, re.I)
                    else (
                        "appliance"
                        if re.search(r"appliance", os, re.I)
                        else (
                            "linux"
                            if re.search(r"linux|ubuntu|debian|suse|red hat", os, re.I)
                            else "unknown"
                        )
                    )
                )
                count = numbers.get(columns.get("count"), 1)
                server = dict(
                    name=label,
                    vcpus=int(ncpu),
                    ram_gib=nram,
                    os=os,
                    optional=optional,
                    quantity=count,
                    evidence=evidence[:250],
                    exclusions=[],
                    disks=[],
                )
                if label in servers and servers[label] != server:
                    return None  # Multiple conflicting inventories need explicit interpretation.
                servers[label] = server
            elif mode == "volumes":
                capacity, performance = numbers.get(columns["size"]), numbers.get(columns["iops"])
                if isinstance(capacity, (int, float)) and isinstance(performance, (int, float)):
                    volumes.setdefault(label, []).append(
                        dict(
                            size_gb=capacity,
                            iops=int(performance),
                            throughput_mb=None,
                            evidence=evidence[:250],
                        )
                    )
    if not servers:
        return None
    for name, server in servers.items():
        server["disks"] = volumes.get(name, [])
    return list(servers.values())
