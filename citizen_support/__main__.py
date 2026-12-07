import argparse
import json
import logging
import sys
from pathlib import Path

from .config import DATA_DIR
from .evaluation import run as evaluate
from .pipeline import build_pipeline
from .prepare import prepare_data


def main() -> int:
    parser = argparse.ArgumentParser(description="Агент обработки обращений граждан")
    parser.add_argument("--verbose", action="store_true", help="Показать статусы обработки в stderr")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare", help="Проверить и подготовить данные")
    appeal = sub.add_parser("process", help="Обработать одно обращение")
    input_source = appeal.add_mutually_exclusive_group(required=True)
    input_source.add_argument("--text", help="Текст учебного обращения")
    input_source.add_argument("--file", type=Path, help="Путь к файлу UTF-8")
    appeal.add_argument("--mode", choices=("baseline", "llm"))
    metrics = sub.add_parser("evaluate", help="Посчитать метрики на размеченных обращениях")
    metrics.add_argument("--mode", choices=("baseline", "llm"))
    metrics.add_argument("--dataset", type=Path, default=DATA_DIR / "evaluation/validation.jsonl")
    metrics.add_argument("--output", type=Path, help="Записать полный JSON в файл")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR,
                        format="%(asctime)s %(levelname)s %(message)s")

    try:
        if args.command == "prepare":
            result = prepare_data()
        elif args.command == "process":
            text = args.text if args.file is None else args.file.read_text(encoding="utf-8-sig")
            result = build_pipeline(args.mode).process(text)
        else:
            result = evaluate(build_pipeline(args.mode), args.dataset)
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                result = {key: value for key, value in result.items() if key != "cases"}
    except (ValueError, OSError, ImportError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get("status") == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
