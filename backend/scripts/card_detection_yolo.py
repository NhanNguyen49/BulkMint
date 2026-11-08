from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any


def load_yolo() -> Any:
    try:
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError as error:
        raise SystemExit(
            "Ultralytics is not installed. Run `uv sync --extra yolo` first."
        ) from error
    return YOLO


def train(args: argparse.Namespace) -> None:
    yolo = load_yolo()
    model = yolo(args.model)
    model.train(
        data=args.data,
        epochs=args.epochs,
        imgsz=args.imgsz,
        project=args.project,
    )


def validate(args: argparse.Namespace) -> None:
    yolo = load_yolo()
    model = yolo(args.model)
    model.val(data=args.data, imgsz=args.imgsz)


def infer(args: argparse.Namespace) -> None:
    yolo = load_yolo()
    model = yolo(args.model)
    model.predict(source=args.source, imgsz=args.imgsz, save=True)


def export(args: argparse.Namespace) -> None:
    yolo = load_yolo()
    model = yolo(args.model)
    model.export(format=args.format)


def existing_path(value: str) -> str:
    path = Path(value).expanduser()
    if not path.exists():
        raise argparse.ArgumentTypeError(f"{value} does not exist")
    return str(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="BulkMint YOLO card detection helper")
    subparsers = parser.add_subparsers(dest="command", required=True)

    train_parser = subparsers.add_parser("train")
    train_parser.add_argument("--data", required=True, type=existing_path)
    train_parser.add_argument("--model", required=True)
    train_parser.add_argument("--epochs", type=int, default=100)
    train_parser.add_argument("--imgsz", type=int, default=1024)
    train_parser.add_argument("--project", required=True)
    train_parser.set_defaults(func=train)

    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("--model", required=True, type=existing_path)
    validate_parser.add_argument("--data", required=True, type=existing_path)
    validate_parser.add_argument("--imgsz", type=int, default=1024)
    validate_parser.set_defaults(func=validate)

    infer_parser = subparsers.add_parser("infer")
    infer_parser.add_argument("--model", required=True, type=existing_path)
    infer_parser.add_argument("--source", required=True, type=existing_path)
    infer_parser.add_argument("--imgsz", type=int, default=1024)
    infer_parser.set_defaults(func=infer)

    export_parser = subparsers.add_parser("export")
    export_parser.add_argument("--model", required=True, type=existing_path)
    export_parser.add_argument("--format", default="onnx")
    export_parser.set_defaults(func=export)

    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
