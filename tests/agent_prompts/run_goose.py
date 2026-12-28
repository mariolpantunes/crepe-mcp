"""Check that a language model can use all served tools: one goose session per server, on the working tree.

Not a unit test: it needs goose and a model server, and a model does not answer twice in the same way.
Sessions run one after another, since the model server is shared. Run it with the project's interpreter:

    venv/bin/python tests/agent_prompts/run_goose.py [--rounds 2] [--only reader deck] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
import pymupdf
import yaml

REPO = Path(__file__).resolve().parents[2]
PASSED_ENV = ("CREPE_HEADLESS_BROWSER_PATH", "CREPE_LIBREOFFICE_PATH", "CREPE_DRAWIO_PATH", "CREPE_ENV_FILE")


@dataclass
class Task:
    """What the model is asked for (in the words of a user, without tool names), and how to see that it was done."""

    server: str
    tools: set[str]
    prompt: str
    files: tuple[str, ...] = ()
    check: Callable[[Path, str], list[str]] = lambda folder, answer: []


@dataclass
class Outcome:
    calls: Counter[str] = field(default_factory=Counter)
    errors: list[str] = field(default_factory=list)
    answer: str = ""
    tokens: int = 0


def check_deck(folder: Path, answer: str) -> list[str]:
    source = "\n".join(path.read_text(encoding="utf-8") for path in (folder / "source").glob("*.md"))
    wanted = {"Photovoltaics": "the renamed slide", "# Wind": "the section divider", "columns": "the two columns"}
    return [f"{what} is missing in the source" for text, what in wanted.items() if text not in source]


def check_report(folder: Path, answer: str) -> list[str]:
    source = (folder / "report.md").read_text(encoding="utf-8")
    problems = [f"no {title!r} in the source" for title in ("Introduction", "Misuse") if title not in source]
    return problems + (["the chapter 'Outlook' was not deleted"] if "Outlook" in source else [])


def check_workbook(folder: Path, answer: str) -> list[str]:
    book = openpyxl.load_workbook(folder / "sales.xlsx")
    cells = [cell.value for sheet in book for row in sheet.iter_rows() for cell in row]
    problems = [] if any(str(value).startswith("=SUM(") for value in cells) else ["no SUM formula"]
    return problems + [f"{value!r} is missing" for value in ("East", 77) if value not in cells]


def check_diagram(folder: Path, answer: str) -> list[str]:
    source = (folder / "arch.drawio").read_text(encoding="utf-8")
    return [f"no {label!r} in the diagram" for label in ("Client", "API Gateway", "Database") if label not in source]


def check_reader(folder: Path, answer: str) -> list[str]:
    return [f"the answer lacks {value!r}" for value in ("41.7", "Brennan") if value not in answer]


TASKS = {
    "deck": Task(
        "presentations",
        {"build", "compile", "presentations"},
        "Make a slide deck titled 'Renewable Energy' by A. Writer with these slides: 'Introduction' with 3 bullets; "
        "'Solar Power' in two columns, 3 facts on the left and the equation $P = IV$ on the right; a section divider "
        "'Wind'; 'Python Example' with a code block that prints 'Hello, clean energy!'. Write it to {out}/deck.pdf "
        "with page previews. Then rename the slide 'Solar Power' to 'Photovoltaics', keep its content, and move the "
        "'Python Example' slide right after 'Introduction'. Write the changed deck to {out}/deck.pptx, and save its "
        "Markdown source in the folder {out}/source. At the end delete the deck from the server; I agree to that.",
        ("deck.pdf", "deck.pptx"),
        check_deck,
    ),
    "report": Task(
        "documents",
        {"build", "compile", "documents"},
        "Write a short report 'AI Safety Summary' by A. Writer: chapter 'Introduction' (2 sentences); chapter 'Key "
        "Risks' with the sections 'Alignment' and 'Misuse' (one paragraph each, and a small table in 'Misuse'); "
        "chapter 'Outlook' (1 sentence). Write it to {out}/report.pdf with page previews. Then delete the chapter "
        "'Outlook', add a sentence to the introduction, write {out}/report.docx, and save the Markdown source as "
        "{out}/report.md. At the end delete the document from the server; I agree to that.",
        ("report.pdf", "report.docx", "report.md"),
        check_report,
    ),
    "workbook": Task(
        "spreadsheets",
        {"build", "spreadsheets"},
        "Make the workbook {out}/sales.xlsx with a sheet 'Sales' (columns Region, Q1, Q2, Total; North 120 and 130, "
        "South 95 and 88; Total is a formula per row) and a sheet 'Notes' (columns Key, Value; one row). Then add the "
        "row East, 77, 80 with its total to 'Sales', and below it a row 'All' with the sum of the totals. Turn this "
        "table into {out}/table.xlsx:\n\n| Model | Score |\n|---|---|\n| A | 0.91 |\n| B | 0.87 |\n\n"
        "Read both workbooks back and tell me the formulas.",
        ("sales.xlsx", "table.xlsx"),
        check_workbook,
    ),
    "diagram": Task(
        "diagrams",
        {"build", "compile", "diagrams"},
        "Draw {out}/arch.drawio: the boxes 'Client', 'Server' and 'Database', with arrows Client to Server and Server "
        "to Database. Then change the label 'Server' to 'API Gateway' without drawing the file again. Check it for "
        "problems, and export {out}/arch.png (twice the size, transparent) and {out}/arch.svg. "
        "Which diagrams are in {out}?",
        ("arch.drawio", "arch.png", "arch.svg"),
        check_diagram,
    ),
    "research": Task(
        "research",
        {"search", "fetch"},
        "Find three papers on concept drift detection in data streams and three on model compression for edge "
        "devices: title, year and link. Then read the Wikipedia article 'Concept drift' and the page "
        "https://example.com and summarise each in one sentence.",
    ),
    "reader": Task(
        "reader",
        {"load", "read", "unload"},
        "Read the paper {out}/paper.pdf. Tell me: its section headings; the accuracy of 'Method B' in Table 1; who "
        "wrote reference [2]; what equation (1) says; on which page 'ablation' is mentioned. Look at page 1 as an "
        "image too. Save the whole paper as Markdown in {out}/paper.md. The paper is confidential: when you are "
        "done, remove what the server keeps about it.",
        ("paper.md",),
        check_reader,
    ),
}


def write_paper(path: Path) -> None:
    """A two-page paper with a ruled table, an equation and references, made up for this check."""
    doc = pymupdf.open()
    prose = "The study compares two methods on public data and reports the mean of five runs with one fixed split. "
    page = doc.new_page()
    page.insert_text((72, 80), "A Small Study of Two Methods", fontsize=18, fontname="hebo")
    y = 120.0
    for number, title in enumerate(("Introduction", "Method"), 1):
        page.insert_text((72, y), f"{number} {title}", fontsize=13, fontname="hebo")
        page.insert_textbox(
            (72, y + 10, 523, y + 90), prose * 4 + "See Table 1, equation (1) and [1], [2].", fontsize=10
        )
        y += 110
    page.insert_text((220, y), "E = a + b", fontsize=10)
    page.insert_text((505, y), "(1)", fontsize=10)
    page.insert_text((72, y + 40), "Table 1. Accuracy of the methods.", fontsize=9)
    for index, (name, value) in enumerate((("Method", "Accuracy (%)"), ("Method A", "38.2"), ("Method B", "41.7"))):
        page.insert_text((80, y + 62 + 16 * index), name, fontsize=9)
        page.insert_text((250, y + 62 + 16 * index), value, fontsize=9)
    for rule in (y + 50, y + 66, y + 100):
        page.draw_line((72, rule), (360, rule), width=0.6)
    page = doc.new_page()
    page.insert_text((72, 80), "3 Results", fontsize=13, fontname="hebo")
    page.insert_textbox(
        (72, 90, 523, 170), "An ablation without the second term loses accuracy. " + prose * 3, fontsize=10
    )
    page.insert_text((72, 200), "References", fontsize=13, fontname="hebo")
    page.insert_text((72, 220), "[1] C. Alvarez, Learning from streams, 2021.", fontsize=10)
    page.insert_text((72, 236), "[2] D. Brennan, A study of small models, 2023.", fontsize=10)
    doc.save(path)
    doc.close()


def recipe(task: Task, prompt: str, source: Path) -> str:
    server = f"crepe-{task.server}"
    env = {name: os.environ[name] for name in PASSED_ENV if name in os.environ}
    extension = {
        "type": "stdio",
        "name": server,
        "cmd": sys.executable,
        "args": ["-m", f"crepe_mcp.server_{task.server}"],
        "timeout": 300,
        "envs": {**env, "PYTHONPATH": str(source)},
    }
    settings = {
        "goose_provider": os.environ.get("GOOSE_PROVIDER", "custom_skynet"),
        "goose_model": os.environ.get("GOOSE_MODEL", "qwen4-35b-a3b"),
        "temperature": 1.0,
    }
    extensions = [extension, {"type": "platform", "name": "skills"}]
    return yaml.safe_dump(
        {"version": "1.0.0", "title": server, "description": server, "prompt": prompt, "extensions": extensions}
        | {"settings": settings}
    )


def read_session(reply: str) -> Outcome:
    """Calls, failed calls and the final answer of a session printed by goose with --output-format json."""
    session = json.loads(reply[reply.index("{") :])
    outcome = Outcome(tokens=(session.get("metadata") or {}).get("total_tokens") or 0)
    names: dict[str, str] = {}
    for part in (part for message in session["messages"] for part in message["content"]):
        if part["type"] == "toolRequest":
            call = part["toolCall"].get("value", {})
            names[part["id"]] = call.get("name", "unreadable call")
            outcome.calls[names[part["id"]].split("__")[-1]] += 1
        elif part["type"] == "toolResponse":
            result = part["toolResult"]
            if result["status"] != "success" or result["value"].get("isError"):
                outcome.errors.append(f"{names.get(part['id'])}: {json.dumps(result)[:400]}")
        elif part["type"] == "text":
            outcome.answer = part["text"]
    return outcome


def run(name: str, task: Task, folder: Path, source: Path, seconds: int) -> dict[str, object]:
    folder.mkdir(parents=True, exist_ok=True)
    if name == "reader":
        write_paper(folder / "paper.pdf")
    recipe_file = folder / "recipe.yaml"
    recipe_file.write_text(recipe(task, task.prompt.replace("{out}", str(folder)), source), encoding="utf-8")
    command = ["goose", "run", "--no-session", "-q", "--output-format", "json", "--max-turns", "30"]
    env = {**os.environ, "GOOSE_MODE": "auto", "GOOSE_MOIM_MESSAGE_FILE": os.devnull}
    started = time.monotonic()
    try:
        done = subprocess.run(
            [*command, "--recipe", str(recipe_file)],
            capture_output=True,
            text=True,
            timeout=seconds,
            env=env,
            cwd=folder,
        )
        (folder / "session.json").write_text(done.stdout, encoding="utf-8")
        outcome = read_session(done.stdout)
        problems = [f"{file} was not written" for file in task.files if not (folder / file).is_file()]
        problems += [f"{tool} was not used" for tool in sorted(task.tools - outcome.calls.keys())]
        problems += task.check(folder, outcome.answer) if not problems else []
    except (subprocess.TimeoutExpired, ValueError, OSError) as error:
        outcome, problems = Outcome(), [f"{type(error).__name__}: {str(error)[:200]}"]
    return {
        "task": name,
        "ok": not problems,
        "seconds": round(time.monotonic() - started),
        "tokens": outcome.tokens,
        "calls": dict(outcome.calls),
        "errors": outcome.errors,
        "problems": problems,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="+", choices=TASKS, default=list(TASKS))
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=600, help="seconds for one session")
    parser.add_argument("--source", type=Path, default=REPO / "src", help="folder with the crepe_mcp package to test")
    parser.add_argument("--out", type=Path, help="folder for the results (default: a new temporary folder)")
    args = parser.parse_args()
    out = (args.out or Path(tempfile.mkdtemp(prefix="crepe-goose-"))).resolve()
    results = []
    for number in range(1, args.rounds + 1):
        for name in args.only:
            result = run(name, TASKS[name], out / f"round{number}" / name, args.source.resolve(), args.timeout)
            results.append(result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    passed = sum(bool(result["ok"]) for result in results)
    print(f"{passed} of {len(results)} sessions ok, {sum(len(r['errors']) for r in results)} failed calls; see {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
