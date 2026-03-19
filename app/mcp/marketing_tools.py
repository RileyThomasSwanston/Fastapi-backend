"""MCP tools for provider-directory PDFs (parse, search, export, enrich)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Any
import tempfile

import pandas as pd

from app.services.marketing.provider_directory import (
    ParseOptions,
    parse_provider_directory,
    search_provider,
    export_to_csv,
    export_to_json,
    enrich_missing_faxes,
)

def parse_directory(file_path: str) -> Dict[str, Any]:
    df = parse_provider_directory(file_path, options=ParseOptions())
    return {"count": len(df), "columns": list(df.columns), "preview": df.head(15).to_dict(orient="records")}


def search_in_directory(
    file_path: str,
    name: Optional[str] = None,
    specialty: Optional[str] = None,
    city: Optional[str] = None,
    state: Optional[str] = None,
) -> List[Dict[str, Any]]:
    df = parse_provider_directory(file_path, options=ParseOptions())
    res = search_provider(df, name=name, specialty=specialty, city=city, state=state)
    return res.to_dict(orient="records")


def export_directory_csv(file_path: str, out_dir: Optional[str] = None, filename: str = "provider_directory.csv") -> str:
    df = parse_provider_directory(file_path, options=ParseOptions())
    out_dir = out_dir or tempfile.gettempdir()
    dest = Path(out_dir) / filename
    return export_to_csv(df, str(dest))


def export_directory_json(file_path: str, out_dir: Optional[str] = None, filename: str = "provider_directory.json") -> str:
    df = parse_provider_directory(file_path, options=ParseOptions())
    out_dir = out_dir or tempfile.gettempdir()
    dest = Path(out_dir) / filename
    return export_to_json(df, str(dest))


def enrich_faxes(
    file_path: str,
    out_dir: Optional[str] = None,
    limit: Optional[int] = 50,
    filename: str = "provider_directory_enriched.csv",
) -> Dict[str, Any]:
    df = parse_provider_directory(file_path, options=ParseOptions())
    missing_before = int((df["fax"].fillna("") == "").sum())

    df2 = enrich_missing_faxes(df, limit=limit)
    missing_after = int((df2["fax"].fillna("") == "").sum())

    out_dir = out_dir or tempfile.gettempdir()
    dest = Path(out_dir) / filename
    saved = export_to_csv(df2, str(dest))

    return {
        "saved_to": saved,
        "total": len(df2),
        "missing_before": missing_before,
        "missing_after": missing_after,
    }
