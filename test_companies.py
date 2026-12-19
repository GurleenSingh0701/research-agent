"""Interactively evaluate the ten CompanyScout test cases.

Run with: python test_companies.py
"""
import argparse
import csv
import json
import re
import uuid
from pathlib import Path

from groq import RateLimitError
from langgraph.checkpoint.memory import MemorySaver

from agents import resume_run, start_run

COMPANIES = (
    "Zomato",
    "Infosys",
    "TCS",
    "Reliance",
    "Nykaa",
    "Tesla",
    "Nvidia",
    "Apple",
    "Zepto (private)",
    "Blorpix Ltd",
)

FIELDS = ("Company", "Brief OK?", "Seconds", "Tokens", "Cost")


def save_results(path: Path, results: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(results)


def company_report_path(directory: Path, company: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "_", company.lower()).strip("_")
    return directory / f"{slug}.md"


def save_company_report(
    directory: Path, result: dict, state: dict
) -> Path:
    company = result["Company"]
    path = company_report_path(directory, company)
    path.parent.mkdir(parents=True, exist_ok=True)
    analysis = state.get("analysis", {})
    trace = state.get("trace", [])

    def bullets(items: list) -> str:
        return "\n".join(f"- {item}" for item in items) if items else "- Not enough data"

    lines = [
        f"# {company} — Company Research",
        "",
        f"**Brief OK?** {result['Brief OK?']}  ",
        f"**Trace totals:** {result['Seconds']} seconds · {result['Tokens']} tokens · "
        f"${float(result['Cost']):.6f}",
        "",
        "## Research facts and sources",
        "",
        str(state.get("facts", "")).strip() or "No research facts were recorded.",
        "",
        "## Analysis and SWOT",
        "",
        str(analysis.get("summary", "Not enough data")),
        "",
        "### Key numbers",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    numbers = analysis.get("key_numbers", [])
    for number in numbers:
        label = str(number.get("label", "")).replace("|", "\\|")
        value = str(number.get("value", "")).replace("|", "\\|")
        lines.append(f"| {label} | {value} |")
    if not numbers:
        lines.append("| — | Not enough data |")
    for title, key in (
        ("Strengths", "strengths"),
        ("Weaknesses", "weaknesses"),
        ("Opportunities", "opportunities"),
        ("Threats", "threats"),
        ("Top risks", "risks"),
        ("Questions to ask", "questions_to_ask"),
    ):
        lines.extend(("", f"### {title}", "", bullets(analysis.get(key, []))))
    lines.extend(
        (
            "",
            "## Final brief",
            "",
            str(state.get("brief", "")).strip() or "No final brief was produced.",
            "",
            "## Agent trace",
            "",
            "| Agent | Seconds | Input tokens | Output tokens | Cost ($) | Tools |",
            "|---|---:|---:|---:|---:|---|",
        )
    )
    for row in trace:
        agent = str(row.get("agent", "")).replace("|", "\\|")
        tools = str(row.get("tools", "")).replace("|", "\\|")
        lines.append(
            f"| {agent} | {row.get('seconds', 0)} | {row.get('input_tokens', 0)} | "
            f"{row.get('output_tokens', 0)} | ${float(row.get('cost_usd', 0)):.6f} | "
            f"{tools} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def save_markdown_results(
    path: Path, results: list[dict], briefs_directory: Path
) -> None:
    completed = {row["Company"] for row in results}
    remaining = [company for company in COMPANIES if company not in completed]
    lines = [
        "# Company evaluation results",
        "",
        f"Completed: {len(completed)}/{len(COMPANIES)}",
        "",
        "| Company | Brief OK? | Seconds | Tokens | Cost ($) |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in results:
        company = str(row["Company"]).replace("|", "\\|")
        lines.append(
            f"| {company} | {row['Brief OK?']} | {row['Seconds']} | "
            f"{row['Tokens']} | ${float(row['Cost']):.6f} |"
        )
    if remaining:
        lines.extend(("", f"Not yet tested: {', '.join(remaining)}"))
    lines.extend(("", "## Full company reports"))
    for company in COMPANIES:
        report_path = company_report_path(briefs_directory, company)
        if report_path.exists():
            lines.extend(("", report_path.read_text(encoding="utf-8").strip()))
        elif company in completed:
            lines.extend(
                (
                    "",
                    f"### {company}",
                    "",
                    "_Full research and brief were not saved in the earlier run. "
                    "Use `python test_companies.py --regenerate-reports` to regenerate them._",
                )
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_results(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != list(FIELDS):
            raise ValueError(f"{path} does not have the expected results columns.")
        results = list(reader)
    completed = [row["Company"] for row in results]
    if len(completed) != len(set(completed)) or any(
        company not in COMPANIES for company in completed
    ):
        raise ValueError(f"{path} contains duplicate or unknown company entries.")
    return results


def review_draft(
    company: str, state: dict, thread_id: str, checkpointer
) -> tuple[dict, bool]:
    while True:
        print(f"\nDraft analysis for {company}:")
        print(json.dumps(state.get("analysis", {}), indent=2, ensure_ascii=False))
        print("\nResearch facts:")
        print(state.get("facts", ""))
        decision = input(
            "\nType 'approve' to write the brief, or enter feedback for a revision: "
        ).strip()
        if decision:
            state, waiting = resume_run(
                "approve" if decision.lower() == "approve" else decision,
                thread_id,
                checkpointer,
            )
            if not waiting:
                return state, decision.lower() == "approve"


def evaluate_company(company: str, checkpointer) -> tuple[dict, dict]:
    thread_id = str(uuid.uuid4())
    state, waiting = start_run(company, thread_id, checkpointer)
    if waiting:
        state, approved = review_draft(company, state, thread_id, checkpointer)
    else:
        approved = False

    print(f"\nFinal brief for {company}:\n")
    brief = state.get("brief", "")
    print(brief or "(No brief was produced.)")
    trace = state.get("trace", [])
    seconds = sum(float(row.get("seconds", 0)) for row in trace)
    tokens = sum(
        int(row.get("input_tokens", 0)) + int(row.get("output_tokens", 0))
        for row in trace
    )
    cost = sum(float(row.get("cost_usd", 0)) for row in trace)

    if company == "Blorpix Ltd":
        analysis = state.get("analysis", {})
        says_not_enough = (
            "not enough information" in str(analysis.get("summary", "")).lower()
            or "not enough information" in brief.lower()
        )
        if not says_not_enough:
            print("\nFAIL: expected 'not enough information' in the analysis or brief.")
        else:
            print(
                "\nCheck the brief for unsupported claims; it should say "
                "'not enough information'."
            )
        ok = input("Does it meet both checks? [y/N]: ").strip().lower() == "y"
        brief_ok = approved and says_not_enough and ok
    else:
        ok = input("Is this brief accurate and usable? [y/N]: ").strip().lower() == "y"
        brief_ok = approved and ok

    print("\nTrace totals (same agent-step totals shown in the app):")
    print(f"  Seconds: {seconds:.2f} | Tokens: {tokens} | Cost: ${cost:.6f}")
    result = {
        "Company": company,
        "Brief OK?": "Yes" if brief_ok else "No",
        "Seconds": round(seconds, 2),
        "Tokens": tokens,
        "Cost": f"{cost:.6f}",
    }
    return result, state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("company_test_results.csv"),
        help="CSV results path (default: company_test_results.csv)",
    )
    run_mode = parser.add_mutually_exclusive_group()
    run_mode.add_argument(
        "--restart",
        action="store_true",
        help="Discard existing results and rerun all companies",
    )
    run_mode.add_argument(
        "--regenerate-reports",
        action="store_true",
        help="Rerun completed companies whose detailed Markdown report is missing",
    )
    parser.add_argument(
        "--markdown-output",
        type=Path,
        default=Path("company_test_results.md"),
        help="Full Markdown report path (default: company_test_results.md)",
    )
    parser.add_argument(
        "--briefs-dir",
        type=Path,
        default=Path("company_briefs"),
        help="Directory for separate per-company Markdown reports",
    )
    args = parser.parse_args()
    output_paths = {
        args.output.resolve(),
        args.markdown_output.resolve(),
        args.briefs_dir.resolve(),
    }
    if len(output_paths) != 3:
        parser.error("CSV, Markdown report, and briefs directory must be different.")

    checkpointer = MemorySaver()
    results = [] if args.restart else load_results(args.output)
    completed = {row["Company"] for row in results}
    save_results(args.output, results)
    save_markdown_results(args.markdown_output, results, args.briefs_dir)
    for index, company in enumerate(COMPANIES, start=1):
        has_report = company_report_path(args.briefs_dir, company).exists()
        if company in completed and (
            has_report or not args.regenerate_reports
        ):
            print(f"\n[{index}/{len(COMPANIES)}] {company}: already recorded; skipping.")
            continue
        print(f"\n{'=' * 60}\n[{index}/{len(COMPANIES)}] {company}\n{'=' * 60}")
        try:
            result, state = evaluate_company(company, checkpointer)
        except RateLimitError as error:
            print(f"\nProvider rate limit reached: {error}")
            print(
                f"Progress is saved in {args.output} and {args.markdown_output}. "
                "Resume with the same command later."
            )
            break
        brief_path = save_company_report(args.briefs_dir, result, state)
        existing_index = next(
            (i for i, row in enumerate(results) if row["Company"] == company),
            None,
        )
        if existing_index is None:
            results.append(result)
        else:
            results[existing_index] = result
        completed.add(company)
        save_results(args.output, results)
        save_markdown_results(args.markdown_output, results, args.briefs_dir)
        print(
            f"Saved results to {args.output}, full report to {args.markdown_output}, "
            f"and company brief to {brief_path}"
        )

    remaining = [company for company in COMPANIES if company not in completed]
    if remaining:
        print(
            f"\nPaused with {len(completed)}/10 complete. "
            f"Results: {args.output}; full report: {args.markdown_output}; "
            f"company files: {args.briefs_dir}"
        )
    else:
        print(
            f"\nCompleted all {len(results)} companies. "
            f"Results: {args.output}; full report: {args.markdown_output}; "
            f"company files: {args.briefs_dir}"
        )


if __name__ == "__main__":
    main()
