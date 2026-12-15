"""Database and persistence reconstruction from Behavioral IR entities and dependencies."""

import keyword
from pathlib import Path
from typing import TYPE_CHECKING

from core.domain.behavior import BehavioralIR, IREntity, IRField

if TYPE_CHECKING:
    from core.domain.discovery import DiscoveryResult

_TYPE_TO_SA = {
    "string": "String(255)",
    "integer": "Integer",
    "number": "Float",
    "boolean": "Boolean",
    "array": "JSON",
    "object": "JSON",
    "unknown": "Text",
}

_TYPE_TO_SQL = {
    "string": "VARCHAR(255)",
    "integer": "INTEGER",
    "number": "DOUBLE PRECISION",
    "boolean": "BOOLEAN",
    "array": "JSON",
    "object": "JSON",
    "unknown": "TEXT",
}

_TYPE_TO_PY = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list[Any]",
    "object": "dict[str, Any]",
    "unknown": "str",
}


def _safe_identifier(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in name.strip())
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"f_{cleaned}"
    if keyword.iskeyword(cleaned) or cleaned in {"metadata", "registry"}:
        cleaned = f"f_{cleaned}"
    return cleaned


def _entity_name_from_path_hint(path_template: str) -> str:
    parts = [
        p
        for p in path_template.split("/")
        if p and not p.startswith("{") and p not in {"api", "v1", "v2"}
    ]
    if not parts:
        return "Resource"
    word = parts[-1].rstrip("s") or parts[-1]
    return word.capitalize()


def _table_name(entity_name: str) -> str:
    base = _safe_identifier(entity_name).lower()
    return base if base.endswith("s") else f"{base}s"


def _synthetic_seed_value(field: IRField, idx: int) -> str:
    if field.field_type == "integer":
        return str(10 + idx)
    if field.field_type == "number":
        return str(round(25.0 + idx * 5.5, 2))
    if field.field_type == "boolean":
        return "True" if idx % 2 == 0 else "False"
    if field.field_type == "array":
        return "[]"
    if field.field_type == "object":
        return "{}"
    if "status" in field.name.lower():
        return "'ACTIVE'"
    return f"'synthetic_{_safe_identifier(field.name)}_{idx}'"


def _extract_catalog_rows(discovery: "DiscoveryResult | None") -> list[dict[str, str]]:
    """Collect unique non-sensitive UI sections and links observed during discovery."""
    if discovery is None:
        return []
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for page in discovery.pages:
        route = (page.route_path or "/")[:120]
        for sec in page.sections:
            title = str(sec.get("heading") or "").strip()[:180]
            summary = str(sec.get("summary") or "").strip()[:400]
            href = str(sec.get("href") or route).strip()[:300]
            if not title or len(title) < 2:
                continue
            key = (title.lower(), href.lower())
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "route": route,
                    "title": title,
                    "summary": summary,
                    "href": href,
                    "category": "section",
                }
            )
            if len(rows) >= 120:
                return rows
        for ctrl in page.controls:
            if not ctrl.visible or not ctrl.href:
                continue
            title = (ctrl.name or ctrl.text or "").strip()[:180]
            href = ctrl.href.strip()[:300]
            if not title or len(title) < 2:
                continue
            key = (title.lower(), href.lower())
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "route": route,
                    "title": title,
                    "summary": f"Observed link on {route}",
                    "href": href,
                    "category": "navigation",
                }
            )
            if len(rows) >= 120:
                return rows
    return rows


class SQLAlchemyPersistenceGenerator:
    """Synthesizes SQLAlchemy ORM models, SQLite/PostgreSQL config, DDL, seeds, and ER diagram."""

    def generate(
        self,
        *,
        output_dir: Path,
        ir: BehavioralIR,
        discovery: "DiscoveryResult | None" = None,
    ) -> dict[str, object]:
        output_dir.mkdir(parents=True, exist_ok=True)
        entities = ir.entities or [
            IREntity(
                name="AppRecord",
                fields=[
                    IRField(name="id", field_type="integer"),
                    IRField(name="name", field_type="string"),
                    IRField(name="status", field_type="string"),
                ],
            )
        ]
        catalog_rows = _extract_catalog_rows(discovery)

        # Infer foreign keys from IR dependencies or `<entity>_id` fields
        entity_tables = {e.name.lower(): _table_name(e.name) for e in entities}

        database_py = '''"""Standalone database session and engine configuration."""

import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from models import Base

_DEFAULT_DB_PATH = (Path(__file__).resolve().parent / "reconstructed_app.db").as_posix()
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{_DEFAULT_DB_PATH}")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, future=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)


def init_db() -> None:
    """Create reconstructed tables if they do not yet exist."""
    Base.metadata.create_all(bind=engine)


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a synchronous SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
'''

        model_lines = [
            '"""Synthesized SQLAlchemy ORM models inferred from Behavioral IR."""',
            "",
            "from datetime import UTC, datetime",
            "from typing import Any",
            "",
            "from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text",
            "from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column",
            "",
            "",
            "class Base(DeclarativeBase):",
            '    """Declarative ORM base."""',
            "",
        ]

        sql_lines = ["-- Initial schema migration generated by REVERSE-X\n"]
        er_lines = ["# Reconstructed Database ER Diagram\n", "```mermaid", "erDiagram"]
        seed_lines = [
            '"""Synthetic test seed script (contains zero production or private data)."""',
            "",
            "from database import SessionLocal, init_db",
            "import models",
            "",
            "",
            "def seed_synthetic_data() -> None:",
            "    init_db()",
            "    with SessionLocal() as db:",
        ]

        created_files: list[str] = []

        seen_tables: set[str] = set()
        for ent in entities:
            cls_base = _safe_identifier(ent.name).capitalize()
            tbl_name = _table_name(ent.name)
            if tbl_name in seen_tables:
                continue
            seen_tables.add(tbl_name)
            cls_name = cls_base
            model_lines.append("")
            model_lines.append(f"class {cls_name}ORM(Base):")
            model_lines.append(f'    __tablename__ = "{tbl_name}"')
            model_lines.append("")
            model_lines.append(
                "    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)"
            )

            sql_cols = ["    id INTEGER PRIMARY KEY AUTOINCREMENT"]
            er_lines.append(f"    {tbl_name.upper()} {{")
            er_lines.append("        int id PK")

            seen_cols = {"id", "created_at"}
            seed_kwargs: list[str] = []

            for f in ent.fields:
                col_name = _safe_identifier(f.name)
                if col_name in seen_cols:
                    continue
                seen_cols.add(col_name)

                sa_type = _TYPE_TO_SA.get(f.field_type, "Text")
                py_type = _TYPE_TO_PY.get(f.field_type, "str")
                sql_type = _TYPE_TO_SQL.get(f.field_type, "TEXT")

                fk_clause = ""
                if col_name.endswith("_id"):
                    ref_base = col_name[:-3].lower()
                    if ref_base in entity_tables and entity_tables[ref_base] != tbl_name:
                        ref_tbl = entity_tables[ref_base]
                        fk_clause = f', ForeignKey("{ref_tbl}.id", ondelete="SET NULL")'
                        er_lines.append(f"        int {col_name} FK")
                    else:
                        er_lines.append(f"        {f.field_type} {col_name}")
                else:
                    er_lines.append(f"        {f.field_type} {col_name}")

                nullable = not f.required or bool(fk_clause)
                py_annot = f"{py_type} | None" if nullable else py_type
                if nullable:
                    default_part = ", default=None"
                else:
                    default_literal = {
                        "integer": "0",
                        "number": "0.0",
                        "boolean": "False",
                        "array": "list",
                        "object": "dict",
                    }.get(f.field_type, "''")
                    default_part = f", default={default_literal}"
                model_lines.append(
                    f"    {col_name}: Mapped[{py_annot}] = mapped_column("
                    f"{sa_type}{fk_clause}, nullable={nullable}{default_part})"
                )
                null_sql = "" if nullable else " NOT NULL"
                sql_cols.append(f"    {col_name} {sql_type}{null_sql}")
                if not fk_clause:
                    seed_kwargs.append(f"{col_name}={_synthetic_seed_value(f, 1)}")

            model_lines.append(
                "    created_at: Mapped[datetime] = mapped_column("
                "DateTime(timezone=True), default=lambda: datetime.now(UTC))"
            )
            sql_cols.append("    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP")
            er_lines.append("        datetime created_at")
            er_lines.append("    }")

            sql_lines.append(
                f"CREATE TABLE IF NOT EXISTS {tbl_name} (\n" + ",\n".join(sql_cols) + "\n);\n"
            )

            if seed_kwargs:
                seed_lines.append(f"        if db.query(models.{cls_name}ORM).count() == 0:")
                seed_lines.append(
                    f"            db.add(models.{cls_name}ORM({', '.join(seed_kwargs)}))"
                )

        # Dedicated searchable PageCatalogORM populated with observed public items
        model_lines.extend(
            [
                "",
                "class PageCatalogORM(Base):",
                '    __tablename__ = "page_catalog"',
                "",
                "    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)",
                "    route: Mapped[str] = mapped_column(String(255), default='/')",
                "    title: Mapped[str] = mapped_column(String(255), default='')",
                "    summary: Mapped[str] = mapped_column(Text, default='')",
                "    href: Mapped[str] = mapped_column(String(512), default='/')",
                "    category: Mapped[str] = mapped_column(String(64), default='section')",
                "    created_at: Mapped[datetime] = mapped_column(",
                "        DateTime(timezone=True), default=lambda: datetime.now(UTC)",
                "    )",
            ]
        )
        sql_lines.append(
            "CREATE TABLE IF NOT EXISTS page_catalog (\n"
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
            "    route VARCHAR(255),\n"
            "    title VARCHAR(255),\n"
            "    summary TEXT,\n"
            "    href VARCHAR(512),\n"
            "    category VARCHAR(64),\n"
            "    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP\n"
            ");\n"
        )
        if catalog_rows:
            seed_lines.append("        if db.query(models.PageCatalogORM).count() == 0:")
            for row in catalog_rows:
                seed_lines.append(
                    "            db.add(models.PageCatalogORM("
                    f"route={row['route']!r}, title={row['title']!r}, "
                    f"summary={row['summary']!r}, href={row['href']!r}, "
                    f"category={row['category']!r}))"
                )

        seed_lines.append("        db.commit()")
        seed_lines.append("")
        seed_lines.append("")
        seed_lines.append("if __name__ == '__main__':")
        seed_lines.append("    seed_synthetic_data()")
        er_lines.append("```")

        (output_dir / "database.py").write_text(database_py, encoding="utf-8")
        (output_dir / "models.py").write_text("\n".join(model_lines) + "\n", encoding="utf-8")
        (output_dir / "seed.py").write_text("\n".join(seed_lines) + "\n", encoding="utf-8")
        migrations_dir = output_dir / "migrations"
        migrations_dir.mkdir(parents=True, exist_ok=True)
        (migrations_dir / "001_initial.sql").write_text("\n".join(sql_lines), encoding="utf-8")
        (output_dir / "er_diagram.md").write_text("\n".join(er_lines) + "\n", encoding="utf-8")

        created_files.extend(
            [
                "database.py",
                "models.py",
                "seed.py",
                "migrations/001_initial.sql",
                "er_diagram.md",
            ]
        )
        return {
            "entities_generated": [e.name for e in entities],
            "files": created_files,
        }
