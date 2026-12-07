"""Launch script for DoodDown (มหาเวทย์ดูดดาว) — Unified Web Extraction Studio."""

from __future__ import annotations

import uvicorn

from dooddown.config import AppSettings


def main() -> None:
    settings = AppSettings()
    print("=" * 68)
    print("  DoodDown (มหาเวทย์ดูดดาว) — Unified Web Extraction Studio")
    print("=" * 68)
    print(f"  Control Center UI : http://{settings.host}:{settings.port}/")
    print(f"  Classroom Sandbox : http://{settings.host}:{settings.port}/sandbox/news/rss.xml")
    print(f"  Training Handbook : http://{settings.host}:{settings.port}/docs-files/course_handbook.html")
    print(f"  Training Slides   : http://{settings.host}:{settings.port}/docs-files/training_slides.html")
    print(f"  OpenAPI Docs      : http://{settings.host}:{settings.port}/docs")
    print("=" * 68)
    uvicorn.run("dooddown.server:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()
