"""Lecture d'un export phpMyAdmin / mysqldump sans serveur MariaDB.

Seules les instructions `CREATE TABLE` (noms des colonnes) et `INSERT INTO … VALUES (…), (…);` sont lues :
le reste (index, AUTO_INCREMENT, SET …) est ignoré. Les valeurs sont rendues en types Python simples
(str, int, float, None). Aucune instruction n'est exécutée.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

_ESCAPES = {"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a"}
_INSERT = re.compile(r"INSERT INTO `(?P<table>[^`]+)` \((?P<cols>[^)]*)\) VALUES\s*", re.S)


def _number(token: str) -> int | float | str | None:
    if token.upper() == "NULL":
        return None
    try:
        return int(token)
    except ValueError:
        pass
    try:
        return float(token)
    except ValueError:
        return token


def _rows(text: str, pos: int) -> tuple[list[list], int]:
    """Lit `(…), (…);` à partir de `pos` ; rend les lignes et la position après le point-virgule."""
    rows: list[list] = []
    n = len(text)
    while pos < n:
        while pos < n and text[pos] in " \t\r\n,":
            pos += 1
        if pos >= n:
            break
        if text[pos] == ";":
            return rows, pos + 1
        if text[pos] != "(":
            raise ValueError(f"export SQL illisible près de la position {pos}")
        pos += 1
        row: list = []
        while True:
            while text[pos] in " \t\r\n":
                pos += 1
            if text[pos] == "'":
                pos += 1
                buf: list[str] = []
                while True:
                    c = text[pos]
                    if c == "\\":
                        nxt = text[pos + 1]
                        buf.append(_ESCAPES.get(nxt, nxt))
                        pos += 2
                    elif c == "'":
                        if text[pos + 1] == "'":  # '' = apostrophe échappée à la mode SQL
                            buf.append("'")
                            pos += 2
                        else:
                            pos += 1
                            break
                    else:
                        buf.append(c)
                        pos += 1
                row.append("".join(buf))
            else:
                end = pos
                while text[end] not in ",)":
                    end += 1
                row.append(_number(text[pos:end].strip()))
                pos = end
            while text[pos] in " \t\r\n":
                pos += 1
            if text[pos] == ",":
                pos += 1
                continue
            if text[pos] == ")":
                pos += 1
                rows.append(row)
                break
            raise ValueError(f"export SQL illisible près de la position {pos}")
    return rows, pos


def iter_tables(text: str) -> Iterator[tuple[str, list[dict]]]:
    """Rend (table, lignes) pour chaque bloc INSERT, dans l'ordre du fichier."""
    pos = 0
    while True:
        m = _INSERT.search(text, pos)
        if not m:
            return
        cols = [c.strip().strip("`") for c in m.group("cols").split(",")]
        rows, pos = _rows(text, m.end())
        out = []
        for r in rows:
            if len(r) != len(cols):
                raise ValueError(f"{m.group('table')} : {len(r)} valeurs pour {len(cols)} colonnes")
            out.append(dict(zip(cols, r)))
        yield m.group("table"), out


def load(path: str | Path) -> dict[str, list[dict]]:
    """Toutes les lignes de l'export, par table (les blocs INSERT d'une même table sont concaténés)."""
    text = Path(path).read_text(encoding="utf-8")
    tables: dict[str, list[dict]] = {}
    for table, rows in iter_tables(text):
        tables.setdefault(table, []).extend(rows)
    return tables
