"""TMDB movie metadata helper (synopsis + cast) for character mapping."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import requests

TMDB_BASE = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/w342"


def _api_key(cfg: dict | None = None) -> str:
    cfg = cfg or {}
    key = str(cfg.get("tmdb_api_key") or "").strip()
    if not key:
        key = str(os.environ.get("TMDB_API_KEY") or "").strip()
    if not key:
        env_path = Path(str(cfg.get("gemini_env_path") or ".env"))
        if env_path.is_file():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if "=" in line and line.strip().startswith("TMDB_API_KEY"):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    return key


def search_movies(query: str, api_key: str, limit: int = 8) -> list[dict[str, Any]]:
    if not query.strip() or not api_key:
        return []
    r = requests.get(f"{TMDB_BASE}/search/movie", params={"api_key": api_key, "query": query}, timeout=20)
    r.raise_for_status()
    results = r.json().get("results") or []
    out = []
    for item in results[:limit]:
        out.append({
            "id": item.get("id"),
            "title": item.get("title") or item.get("original_title") or "",
            "year": (item.get("release_date") or "")[:4],
            "overview": item.get("overview") or "",
            "poster": (IMAGE_BASE + item["poster_path"]) if item.get("poster_path") else "",
        })
    return out


def movie_details(movie_id: int, api_key: str) -> dict[str, Any]:
    r = requests.get(f"{TMDB_BASE}/movie/{movie_id}", params={"api_key": api_key, "append_to_response": "credits"}, timeout=20)
    r.raise_for_status()
    data = r.json()
    credits = data.get("credits") or {}
    cast = []
    for person in (credits.get("cast") or [])[:25]:
        cast.append({
            "name": person.get("name") or "",
            "character": person.get("character") or "",
            "profile": (IMAGE_BASE + person["profile_path"]) if person.get("profile_path") else "",
        })
    return {
        "id": data.get("id"),
        "title": data.get("title") or data.get("original_title") or "",
        "year": (data.get("release_date") or "")[:4],
        "overview": data.get("overview") or "",
        "genres": [g.get("name") for g in (data.get("genres") or []) if g.get("name")],
        "cast": cast,
        "poster": (IMAGE_BASE + data["poster_path"]) if data.get("poster_path") else "",
    }


def build_movie_context(details: dict[str, Any]) -> dict[str, Any]:
    characters = []
    for person in details.get("cast", []):
        role = str(person.get("character") or "").strip()
        if not role:
            continue
        names = [x.strip() for x in role.replace(" / ", "/").split("/") if x.strip()]
        for char_name in names:
            aliases = {char_name, person.get("name", "")}
            characters.append({
                "name": char_name,
                "actor": person.get("name", ""),
                "aliases": sorted(a for a in aliases if a),
                "trigger_words": [char_name],
                "intro_done": False,
                "profile_url": person.get("profile", ""),
            })
    # de-duplicate by name
    seen = set()
    unique = []
    for c in characters:
        if c["name"] in seen:
            continue
        seen.add(c["name"])
        unique.append(c)
    return {
        "movie": {
            "id": details.get("id"),
            "title": details.get("title", ""),
            "year": details.get("year", ""),
            "genres": details.get("genres", []),
            "overview": details.get("overview", ""),
            "poster": details.get("poster", ""),
        },
        "synopsis": details.get("overview", ""),
        "characters": unique,
        "relations": [],
        "intro_events": [],
    }


def tmdb_api_key(cfg: dict | None = None) -> str:
    return _api_key(cfg)
