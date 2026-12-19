"""명령줄: python -m studio make 영상.mp4 … / python -m studio rebuild 패키지폴더"""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import settings


def _yes(v: str) -> bool:
    return str(v).strip().lower() in ("yes", "y", "true", "1", "예", "네")


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    st = settings()
    ap = argparse.ArgumentParser(prog="studio", description=f"리즈 편집 스튜디오 v{__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make", help="영상 → 프리미어 편집 패키지")
    mk.add_argument("videos", nargs="+")
    mk.add_argument("--format", default=st["format"], choices=["auto", "short", "long"])
    mk.add_argument("--cast", default=st["cast"])
    mk.add_argument("--context", default=st["context"])
    mk.add_argument("--model", default=st["model"])
    mk.add_argument("--output", default=st["output"])
    mk.add_argument("--no-ai", action="store_true", default=not _yes(st["ai"]))
    mk.add_argument("--no-sfx", action="store_true", default=not _yes(st["sfx"]))
    mk.add_argument("--no-bgm", action="store_true", default=not _yes(st["bgm"]))
    mk.add_argument("--no-preview", action="store_true", default=not _yes(st["preview"]))
    rb = sub.add_parser("rebuild", help="자막편집.txt를 고친 뒤 다시 만들기")
    rb.add_argument("folder")
    rb.add_argument("--no-preview", action="store_true", default=not _yes(st["preview"]))
    args = ap.parse_args(argv)

    print(f"리즈 편집 스튜디오 v{__version__}", flush=True)
    from . import pipeline
    try:
        if args.cmd == "make":
            pipeline.make(args.videos, fmt=args.format, cast=args.cast, context=args.context, model=args.model,
                          use_ai=not args.no_ai, sfx=not args.no_sfx, bgm=not args.no_bgm,
                          preview=not args.no_preview, output=args.output)
        else:
            pipeline.rebuild(args.folder, preview=not args.no_preview)
    except RuntimeError as e:
        print(f"\n[실패] {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
