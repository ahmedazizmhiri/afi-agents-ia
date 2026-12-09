"""Sauvegarde, vérification et restauration de la base et du journal d'audit.

Depuis `backend/` :
    python -m app.core.backup creer [--dossier D] [--garder N] [--sans-chiffrement]
    python -m app.core.backup verifier ARCHIVE
    python -m app.core.backup restaurer ARCHIVE --vers URL_D_UNE_BASE_VIDE
    python -m app.core.backup controler-journal [--dossier D]
    python -m app.core.backup generer-cle

Une sauvegarde contient une image cohérente de toutes les tables (une ligne JSON par enregistrement) et un
manifeste : nombre de lignes et empreinte SHA-256 de chaque table, tête de la chaîne du journal d'audit.
L'archive est chiffrée et authentifiée (Fernet : AES-128-CBC + HMAC-SHA256) avec AFI_BACKUP_KEY, clé conservée
hors des sauvegardes. Le format est logique : une sauvegarde SQLite se restaure dans MariaDB et inversement.

À côté de chaque archive, une « ancre » en clair (empreinte de l'archive, nombre d'entrées et tête du journal)
permet de contrôler sans la clé que le journal vivant n'a été ni réécrit ni tronqué depuis la sauvegarde.
Les ancres sont conservées quand les archives anciennes sont supprimées.

Les sessions de connexion ne sont pas sauvegardées : une restauration oblige chacun à se reconnecter.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Table, create_engine, func, select
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.orm import Session

from . import audit
from . import db as core_db
from .config import get_settings

FORMAT = 1
APPLICATION = "afi-agents-ia 0.1.0"
NAME_RE = re.compile(r"^afi-sauvegarde-(\d{8}T\d{6}Z)\.(afib|zip)$")
MANIFEST = "manifeste.json"
JOURNAL_FILE = "tables/audit_journal.jsonl"
EXCLUDED = {"auth_sessions", "auth_connexions_en_cours"}  # données de session : jamais sauvegardées
CHUNK = 500


class BackupError(Exception):
    """Opération refusée ; le message s'adresse à l'exploitant."""


def generate_key() -> str:
    return Fernet.generate_key().decode("ascii")


def _fernet(key: str) -> Fernet:
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as exc:
        raise BackupError("AFI_BACKUP_KEY invalide : générez-la avec `python -m app.core.backup generer-cle`.") from exc


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tables() -> list[Table]:
    core_db.load_models()
    return [t for t in core_db.Base.metadata.sorted_tables if t.name not in EXCLUDED]


def _write_private(path: Path, data: bytes) -> None:
    """Écriture atomique, lisible par le seul compte de service (POSIX)."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------------------------------------- export
@contextmanager
def _snapshot(url: str) -> Iterator[Connection]:
    """Connexion en lecture sur une image cohérente de la base, même pendant des écritures."""
    if url.startswith("sqlite"):
        db_path = make_url(url).database
        if not db_path or db_path == ":memory:" or not Path(db_path).is_file():
            raise BackupError(f"Base SQLite introuvable : {db_path}")
        fd, tmp = tempfile.mkstemp(prefix="afi-instantane-", suffix=".db")
        os.close(fd)
        try:
            src = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)  # API de sauvegarde en ligne de SQLite
            finally:
                dst.close()
                src.close()
            eng = create_engine(f"sqlite:///{Path(tmp).as_posix()}")
            try:
                with eng.connect() as conn:
                    yield conn
            finally:
                eng.dispose()
        finally:
            os.unlink(tmp)
    else:  # pragma: no cover - MariaDB (InnoDB) en production
        eng = create_engine(url)
        try:
            with eng.connect() as conn:
                conn.exec_driver_sql("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                conn.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT")
                yield conn
                conn.rollback()
        finally:
            eng.dispose()


def _encode(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _export(conn: Connection) -> tuple[dict[str, bytes], dict[str, dict]]:
    files: dict[str, bytes] = {}
    meta: dict[str, dict] = {}
    for table in _tables():
        cols = [c.name for c in table.columns]
        stmt = select(table)
        if len(table.primary_key.columns):
            stmt = stmt.order_by(*table.primary_key.columns)
        buf = io.BytesIO()
        count = 0
        for row in conn.execute(stmt).mappings():
            line = json.dumps({c: _encode(row[c]) for c in cols}, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"))
            buf.write(line.encode("utf-8") + b"\n")
            count += 1
        data = buf.getvalue()
        files[f"tables/{table.name}.jsonl"] = data
        meta[table.name] = {"lignes": count, "sha256": _sha(data), "colonnes": cols}
    return files, meta


def _journal_of(data: bytes) -> dict[str, Any]:
    entries = []
    for line in data.splitlines():
        if line.strip():
            row = json.loads(line)
            row["ts"] = datetime.fromisoformat(row["ts"])
            entries.append(SimpleNamespace(**row))
    return audit.verify_entries(entries)


# --------------------------------------------------------------------------------------------- création
def create_backup(dest: Path | str | None = None, keep: int | None = None, allow_plain: bool = False,
                  now: datetime | None = None) -> dict[str, Any]:
    settings = get_settings()
    dest = Path(dest or settings.backup_dir)
    keep = keep if keep is not None else settings.backup_keep
    if keep < 1:
        raise BackupError("Il faut garder au moins une sauvegarde (--garder ≥ 1).")
    key = settings.backup_key
    if key:
        fernet = _fernet(key)
    elif not allow_plain and not settings.demo_mode:
        raise BackupError("AFI_BACKUP_KEY absente : les sauvegardes de production doivent être chiffrées "
                          "(`generer-cle`). Option --sans-chiffrement possible mais déconseillée.")
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    name = f"afi-sauvegarde-{stamp}.{'afib' if key else 'zip'}"
    dest.mkdir(parents=True, exist_ok=True)
    if any((dest / f"afi-sauvegarde-{stamp}.{ext}").exists() for ext in ("afib", "zip")):
        raise BackupError(f"Une sauvegarde horodatée {stamp} existe déjà.")

    with _snapshot(settings.database_url) as conn:
        dialect = conn.dialect.name
        files, tables = _export(conn)
    journal = _journal_of(files[JOURNAL_FILE])
    manifest = {
        "format": FORMAT, "application": APPLICATION, "cree_le": now.isoformat(timespec="seconds"),
        "base": dialect, "chiffree": bool(key), "tables": tables,
        "journal": {"entrees": journal["entries"], "id_tete": journal["head_id"], "tete": journal["head"],
                    "chaine_valide": journal["ok"], "premiere_entree_invalide": journal["first_invalid_id"]},
    }
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
        for fname, data in files.items():
            zf.writestr(fname, data)
    payload = zbuf.getvalue()
    if key:
        payload = fernet.encrypt(payload)
    _write_private(dest / name, payload)
    anchor = {"archive": name, "cree_le": manifest["cree_le"], "sha256_archive": _sha(payload),
              "journal": manifest["journal"]}
    _write_private(dest / f"afi-sauvegarde-{stamp}.ancre.json",
                   json.dumps(anchor, ensure_ascii=False, indent=2).encode("utf-8"))
    removed = prune(dest, keep)
    total = sum(t["lignes"] for t in tables.values())
    with core_db.session() as db:  # trace dans le journal vivant (elle figurera dans la sauvegarde suivante)
        audit.append(db, actor="systeme", role="exploitation", module="core", action="sauvegarde.creation",
                     object_type="sauvegarde", object_id=name,
                     details={"tables": len(tables), "lignes": total, "chiffree": bool(key),
                              "journal_entrees": journal["entries"], "chaine_valide": journal["ok"],
                              "supprimees": removed})
    return {"archive": str(dest / name), "chiffree": bool(key), "tables": len(tables), "lignes": total,
            "taille_octets": len(payload), "journal": manifest["journal"], "supprimees": removed}


def prune(dest: Path, keep: int) -> list[str]:
    """Supprime les archives au-delà des `keep` plus récentes (les ancres, minuscules, sont gardées)."""
    archives = [p for p in dest.iterdir() if p.is_file() and NAME_RE.match(p.name)]
    archives.sort(key=lambda p: NAME_RE.match(p.name).group(1), reverse=True)
    removed = []
    for old in archives[keep:]:
        old.unlink()
        removed.append(old.name)
    return removed


# ------------------------------------------------------------------------------------------ vérification
def _open(path: Path, key: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    if not NAME_RE.match(path.name):
        raise BackupError(f"Nom d'archive inattendu : {path.name}")
    raw = path.read_bytes()
    if path.suffix == ".afib":
        if not key:
            raise BackupError("Archive chiffrée : AFI_BACKUP_KEY est nécessaire pour la lire.")
        try:
            raw = _fernet(key).decrypt(raw)
        except InvalidToken as exc:
            raise BackupError("Archive altérée ou clé incorrecte (contrôle d'authenticité en échec).") from exc
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
    except zipfile.BadZipFile as exc:
        raise BackupError("Archive illisible.") from exc
    if MANIFEST not in files:
        raise BackupError("Manifeste absent de l'archive.")
    manifest = json.loads(files.pop(MANIFEST))
    if manifest.get("format") != FORMAT:
        raise BackupError(f"Format de sauvegarde {manifest.get('format')} non pris en charge.")
    return manifest, files


def verify_archive(path: Path | str, key: str | None = None) -> dict[str, Any]:
    path = Path(path)
    key = get_settings().backup_key if key is None else key
    manifest, files = _open(path, key)
    problems = []
    anchor_path = path.with_name(f"afi-sauvegarde-{NAME_RE.match(path.name).group(1)}.ancre.json")
    if anchor_path.is_file():
        anchor = json.loads(anchor_path.read_text(encoding="utf-8"))
        if anchor.get("sha256_archive") != _sha(path.read_bytes()):
            problems.append("Empreinte de l'archive différente de son ancre (fichier remplacé ou altéré).")
    expected = {f"tables/{n}.jsonl" for n in manifest["tables"]}
    for name, meta in manifest["tables"].items():
        data = files.get(f"tables/{name}.jsonl")
        if data is None:
            problems.append(f"Table {name} absente de l'archive.")
            continue
        if _sha(data) != meta["sha256"]:
            problems.append(f"Table {name} : empreinte différente du manifeste (contenu altéré).")
        lines = data.count(b"\n")
        if lines != meta["lignes"]:
            problems.append(f"Table {name} : {lines} lignes au lieu de {meta['lignes']}.")
    if set(files) - expected:
        problems.append(f"Fichiers inattendus : {', '.join(sorted(set(files) - expected))}.")
    if JOURNAL_FILE not in files:
        problems.append("Journal d'audit absent de l'archive.")
    else:
        journal = _journal_of(files[JOURNAL_FILE])
        if not journal["ok"]:
            problems.append(f"Chaîne du journal d'audit rompue à l'entrée {journal['first_invalid_id']}.")
        if journal["entries"] != manifest["journal"]["entrees"] or journal["head"] != manifest["journal"]["tete"]:
            problems.append("Tête du journal d'audit différente du manifeste.")
    return {"ok": not problems, "archive": path.name, "cree_le": manifest["cree_le"],
            "chiffree": path.suffix == ".afib", "base": manifest.get("base"), "tables": len(manifest["tables"]),
            "lignes": sum(t["lignes"] for t in manifest["tables"].values()), "journal": manifest["journal"],
            "problemes": problems}


# ------------------------------------------------------------------------------------------- restauration
def _decode(row: dict[str, Any], table: Table) -> dict[str, Any]:
    unknown = set(row) - set(table.columns.keys())
    if unknown:
        raise BackupError(f"Colonnes inconnues dans {table.name} : {', '.join(sorted(unknown))}.")
    out = {}
    for name, value in row.items():
        try:
            kind = table.columns[name].type.python_type
        except NotImplementedError:  # pragma: no cover - types sans équivalent Python
            kind = None
        if value is not None and kind is datetime:
            value = datetime.fromisoformat(value)
        elif value is not None and kind is date:
            value = date.fromisoformat(value)
        out[name] = value
    return out


def restore(path: Path | str, target_url: str, key: str | None = None) -> dict[str, Any]:
    """Restaure dans une base VIDE (jamais d'écrasement), puis revérifie lignes et journal."""
    path = Path(path)
    key = get_settings().backup_key if key is None else key
    report = verify_archive(path, key)
    if not report["ok"]:
        raise BackupError("Archive non conforme, restauration refusée : " + " ".join(report["problemes"]))
    manifest, files = _open(path, key)
    tables = {t.name: t for t in _tables()}
    unknown = set(manifest["tables"]) - set(tables)
    if unknown:
        raise BackupError(f"Tables inconnues de cette version de l'application : {', '.join(sorted(unknown))}.")
    eng = create_engine(target_url)
    try:
        core_db.create_all(eng)
        with eng.connect() as conn:
            busy = [n for n, t in tables.items()
                    if conn.execute(select(func.count()).select_from(t)).scalar_one()]
        if busy:
            raise BackupError(f"La base cible n'est pas vide ({', '.join(busy[:4])}…) : restauration refusée.")
        with eng.begin() as conn:
            for name, table in tables.items():
                if name not in manifest["tables"]:
                    continue
                rows = [_decode(json.loads(line), table)
                        for line in files[f"tables/{name}.jsonl"].splitlines() if line.strip()]
                for i in range(0, len(rows), CHUNK):
                    conn.execute(table.insert(), rows[i:i + CHUNK])
        with Session(eng) as db:
            for name, meta in manifest["tables"].items():
                count = db.execute(select(func.count()).select_from(tables[name])).scalar_one()
                if count != meta["lignes"]:
                    raise BackupError(f"Après restauration, {name} compte {count} lignes au lieu de {meta['lignes']}.")
            chain = audit.verify_entries(
                db.execute(select(audit.AuditEntry).order_by(audit.AuditEntry.id)).scalars())
            if not chain["ok"] or chain["head"] != manifest["journal"]["tete"]:
                raise BackupError("Après restauration, la chaîne du journal d'audit ne correspond pas.")
            audit.append(db, actor="systeme", role="exploitation", module="core", action="sauvegarde.restauration",
                         object_type="sauvegarde", object_id=path.name,
                         details={"cree_le": manifest["cree_le"], "lignes": report["lignes"],
                                  "journal_entrees": chain["entries"]})
    finally:
        eng.dispose()
    return {"ok": True, "archive": path.name, "tables": report["tables"], "lignes": report["lignes"],
            "journal": manifest["journal"]}


# --------------------------------------------------------------------------------------- contrôle journal
def check_journal(dest: Path | str | None = None) -> dict[str, Any]:
    """Le journal vivant contient-il encore, à l'identique, la tête enregistrée à chaque sauvegarde ?"""
    dest = Path(dest or get_settings().backup_dir)
    anchors = sorted(dest.glob("afi-sauvegarde-*.ancre.json")) if dest.is_dir() else []
    problems = []
    with core_db.session() as db:
        live = audit.verify(db)
        if not live["ok"]:
            problems.append(f"Chaîne du journal rompue à l'entrée {live['first_invalid_id']}.")
        for anchor_path in anchors:
            try:
                journal = json.loads(anchor_path.read_text(encoding="utf-8"))["journal"]
            except (ValueError, KeyError, TypeError):
                problems.append(f"{anchor_path.name} : ancre illisible.")
                continue
            if not journal.get("entrees"):
                continue
            entry = db.get(audit.AuditEntry, journal["id_tete"])
            if entry is None or entry.hash != journal["tete"]:
                problems.append(f"{anchor_path.name} : l'entrée n° {journal['id_tete']} ne correspond plus à la "
                                "sauvegarde (journal réécrit ou tronqué).")
    return {"ok": not problems, "entrees": live["entries"], "ancres": len(anchors), "problemes": problems}


# --------------------------------------------------------------------------------------------- ligne de commande
def _print(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.core.backup",
                                     description="Sauvegarde de la base et du journal d'audit AFI.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_create = sub.add_parser("creer", help="créer une sauvegarde (chiffrée si AFI_BACKUP_KEY est définie)")
    p_create.add_argument("--dossier", help="dossier des sauvegardes (défaut : AFI_BACKUP_DIR)")
    p_create.add_argument("--garder", type=int, help="nombre d'archives conservées (défaut : AFI_BACKUP_KEEP)")
    p_create.add_argument("--sans-chiffrement", action="store_true", help="déconseillé en production")
    p_verify = sub.add_parser("verifier", help="contrôler une archive (authenticité, empreintes, journal)")
    p_verify.add_argument("archive")
    p_restore = sub.add_parser("restaurer", help="restaurer une archive dans une base vide")
    p_restore.add_argument("archive")
    p_restore.add_argument("--vers", required=True, help="URL SQLAlchemy de la base cible, qui doit être vide")
    p_journal = sub.add_parser("controler-journal", help="comparer le journal vivant aux ancres des sauvegardes")
    p_journal.add_argument("--dossier")
    sub.add_parser("generer-cle", help="générer une clé de chiffrement pour AFI_BACKUP_KEY")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "generer-cle":
            print(generate_key())
            print("À placer dans AFI_BACKUP_KEY (fichier .env du serveur) et à conserver aussi HORS des "
                  "sauvegardes : sans elle, aucune archive ne peut être relue.", file=sys.stderr)
            return 0
        if args.cmd == "creer":
            result = create_backup(args.dossier, args.garder, allow_plain=args.sans_chiffrement)
            _print(result)
            if not result["journal"]["chaine_valide"]:
                print("ALERTE : chaîne du journal d'audit rompue. Archive conservée pour analyse.", file=sys.stderr)
                return 1
            return 0
        if args.cmd == "verifier":
            result = verify_archive(args.archive)
        elif args.cmd == "restaurer":
            result = restore(args.archive, args.vers)
        else:
            result = check_journal(args.dossier)
        _print(result)
        return 0 if result["ok"] else 1
    except BackupError as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
