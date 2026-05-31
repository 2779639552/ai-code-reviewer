"""
Report generation for AI code review results.

Supports multiple output formats:
- Terminal (colored, structured)
- Markdown (for PR comments or files)
- JSON (for programmatic consumption)
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from .analyzer import AnalysisResult, Finding


# Terminal color helpers
class Colors:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"

    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"

    BG_RED = "\033[41m"
    BG_YELLOW = "\033[43m"
    BG_GREEN = "\033[42m"


SEVERITY_ICONS = {
    "critical": "🔴",
    "medium": "🟡",
    "low": "🟢",
}

SEVERITY_COLORS = {
    "critical": Colors.RED,
    "medium": Colors.YELLOW,
    "low": Colors.GREEN,
}

CATEGORY_ICONS = {
    "security": "🔒",
    "bug": "🐛",
    "performance": "⚡",
    "maintainability": "🔧",
    "style": "🎨",
}


class Reporter:
    """Generates review reports in multiple formats."""

    def __init__(self, use_colors: bool = True):
        self.use_colors = use_colors and sys.stdout.isatty()

    def render(self, result: AnalysisResult, fmt: str = "terminal") -> str:
        """Render analysis result in the specified format."""
        if fmt == "json":
            return self._render_json(result)
        elif fmt == "markdown":
            return self._render_markdown(result)
        else:
            return self._render_terminal(result)

    def output(
        self,
        result: AnalysisResult,
        fmt: str = "terminal",
        output_file: Optional[Path] = None,
    ) -> None:
        """Render and output the result to console and/or file."""
        output = self.render(result, fmt)

        if output_file:
            output_file.write_text(output, encoding="utf-8")
            print(f"\n📄 Report saved to: {output_file}")

        if fmt == "terminal":
            # Terminal output is printed progressively during analysis
            # Here we print the final header
            pass
        else:
            print(output)

    # ------------------------------------------------------------------
    # Terminal output
    # ------------------------------------------------------------------

    def print_header(self, pr_info) -> None:
        """Print the review header."""
        c = Colors
        width = 70

        print()
        print(c.BOLD + c.CYAN + "╔" + "═" * width + "╗" + c.RESET)
        print(c.BOLD + c.CYAN + "║" + c.RESET
              + "  🤖 AI Code Review Report".center(width - 4)
              + c.BOLD + c.CYAN + "║" + c.RESET)
        print(c.BOLD + c.CYAN + "╠" + "═" * width + "╣" + c.RESET)

        title = f"PR #{pr_info.number}: {pr_info.title}"
        if len(title) > width - 4:
            title = title[:width - 7] + "..."

        print(c.BOLD + c.CYAN + "║" + c.RESET
              + f"  {c.BOLD}{title}{c.RESET}".ljust(width + self._pad(title, width))
              + c.BOLD + c.CYAN + "║" + c.RESET)

        print(c.BOLD + c.CYAN + "║" + c.RESET
              + f"  {c.DIM}by {pr_info.author}  |  "
              f"{pr_info.changed_files} files  |  "
              f"+{pr_info.additions}/-{pr_info.deletions}{c.RESET}"
              .ljust(width + self._pad("x", width))
              + c.BOLD + c.CYAN + "║" + c.RESET)

        print(c.BOLD + c.CYAN + "╚" + "═" * width + "╝" + c.RESET)

    def print_summary(self, summary: str) -> None:
        """Print the PR summary section."""
        c = Colors
        print(f"\n{c.BOLD}{c.BLUE}📋 PR Summary{c.RESET}")
        print(c.BLUE + "─" * 50 + c.RESET)
        print(summary)

    def print_findings(self, findings: list[Finding]) -> None:
        """Print risk findings."""
        c = Colors
        print(f"\n{c.BOLD}{c.RED}🔍 Risk Analysis{c.RESET}")
        print(c.RED + "─" * 50 + c.RESET)

        if not findings:
            print(f"  {c.GREEN}✅ No significant risks detected.{c.RESET}")
            return

        # Sort by severity
        severity_order = {"critical": 0, "medium": 1, "low": 2}
        sorted_findings = sorted(
            findings,
            key=lambda f: severity_order.get(f.severity, 9),
        )

        # Count by severity
        counts = {"critical": 0, "medium": 0, "low": 0}
        for f in sorted_findings:
            counts[f.severity] = counts.get(f.severity, 0) + 1

        summary_parts = []
        if counts["critical"]:
            summary_parts.append(f"{c.RED}{c.BOLD}🔴 {counts['critical']} Critical{c.RESET}")
        if counts["medium"]:
            summary_parts.append(f"{c.YELLOW}🟡 {counts['medium']} Medium{c.RESET}")
        if counts["low"]:
            summary_parts.append(f"{c.GREEN}🟢 {counts['low']} Low{c.RESET}")

        print(f"  Found: {', '.join(summary_parts)}")
        print()

        for i, finding in enumerate(sorted_findings):
            sev_color = SEVERITY_COLORS.get(finding.severity, c.RESET)
            icon = SEVERITY_ICONS.get(finding.severity, "•")
            cat_icon = CATEGORY_ICONS.get(finding.category, "📌")

            print(f"  {c.BOLD}#{i + 1}{c.RESET} "
                  f"{icon} {sev_color}{c.BOLD}{finding.severity.upper()}{c.RESET} "
                  f"{cat_icon} {finding.category}")
            print(f"     {c.BOLD}Issue:{c.RESET} {finding.title}")
            print(f"     {c.BOLD}File:{c.RESET} {finding.file}")
            if finding.line and finding.line != "(see diff)":
                print(f"     {c.BOLD}Line:{c.RESET} {finding.line}")
            print(f"     {c.BOLD}Fix:{c.RESET} {finding.suggestion[:300]}")

            conf_color = (c.GREEN if finding.confidence == "high"
                          else c.YELLOW if finding.confidence == "medium"
                          else c.DIM)
            print(f"     {c.BOLD}Confidence:{c.RESET} {conf_color}{finding.confidence}{c.RESET}")

            if finding.code_snippet:
                print(f"     {c.DIM}```{c.RESET}")
                for line in finding.code_snippet.split("\n")[:5]:
                    print(f"     {c.DIM}{line}{c.RESET}")
                print(f"     {c.DIM}```{c.RESET}")

            print()

    def print_suggestions(self, suggestions: list[Finding]) -> None:
        """Print review suggestions."""
        c = Colors
        print(f"\n{c.BOLD}{c.GREEN}💡 Review Suggestions{c.RESET}")
        print(c.GREEN + "─" * 50 + c.RESET)

        if not suggestions:
            print(f"  {c.GREEN}✅ No additional suggestions.{c.RESET}")
            return

        for i, s in enumerate(suggestions):
            priority_color = (c.RED if s.severity == "critical"
                              else c.YELLOW if s.severity == "medium"
                              else c.GREEN)

            print(f"  {c.BOLD}#{i + 1}{c.RESET} "
                  f"[{priority_color}{s.severity.upper()}{c.RESET}] "
                  f"{c.CYAN}{s.category}{c.RESET}")
            print(f"     {c.BOLD}Title:{c.RESET} {s.title}")
            print(f"     {c.BOLD}File:{c.RESET} {s.file}")
            print(f"     {c.BOLD}Recommendation:{c.RESET} {s.suggestion[:300]}")

            if s.code_snippet:
                print(f"     {c.DIM}```{c.RESET}")
                for line in s.code_snippet.split("\n")[:8]:
                    print(f"     {c.DIM}{line}{c.RESET}")
                print(f"     {c.DIM}```{c.RESET}")
            print()

    def print_stats(self, stats: dict) -> None:
        """Print analysis statistics."""
        c = Colors
        print(f"\n{c.DIM}{'─' * 50}{c.RESET}")
        print(f"{c.DIM}📊 Analysis Stats{c.RESET}")
        print(f"{c.DIM}   Model: {stats.get('model_used', 'N/A')}{c.RESET}")
        print(f"{c.DIM}   Files analyzed: {stats.get('files_analyzed', 0)}{c.RESET}")
        print(f"{c.DIM}   Risks found: {stats.get('risk_findings', 0)}{c.RESET}")
        print(f"{c.DIM}   Suggestions: {stats.get('suggestions', 0)}{c.RESET}")
        print(f"{c.DIM}   Time: {stats.get('elapsed_seconds', 0)}s{c.RESET}")

    # ------------------------------------------------------------------
    # Markdown output
    # ------------------------------------------------------------------

    def _render_markdown(self, result: AnalysisResult) -> str:
        """Generate a markdown report suitable for PR comments."""
        lines = []
        lines.append("# 🤖 AI Code Review Report")
        lines.append(f"*Generated at {datetime.now().strftime('%Y-%m-%d %H:%M')}*")
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append("## 📋 Summary")
        lines.append("")
        lines.append(result.summary)
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append("## 🔍 Risk Analysis")

        if not result.findings:
            lines.append("")
            lines.append("✅ **No significant risks detected.**")
        else:
            severity_order = {"critical": 0, "medium": 1, "low": 2}
            sorted_findings = sorted(
                result.findings,
                key=lambda f: severity_order.get(f.severity, 9),
            )

            for f in sorted_findings:
                icon = SEVERITY_ICONS.get(f.severity, "•")
                cat_icon = CATEGORY_ICONS.get(f.category, "📌")
                lines.append("")
                lines.append(f"### {icon} [{f.severity.upper()}] {cat_icon} {f.title}")
                lines.append("")
                lines.append(f"| Field | Detail |")
                lines.append(f"|-------|--------|")
                lines.append(f"| **File** | `{f.file}` |")
                lines.append(f"| **Line** | {f.line} |")
                lines.append(f"| **Category** | {f.category} |")
                lines.append(f"| **Confidence** | {f.confidence} |")
                lines.append("")
                lines.append(f"**Issue:** {f.description}")
                lines.append("")
                lines.append(f"**Suggestion:** {f.suggestion}")
                if f.code_snippet:
                    lines.append("")
                    lines.append("```")
                    lines.append(f.code_snippet)
                    lines.append("```")
                lines.append("")

        lines.append("---")
        lines.append("")
        lines.append("## 💡 Review Suggestions")

        if not result.suggestions:
            lines.append("")
            lines.append("✅ No additional suggestions.")
        else:
            for s in result.suggestions:
                lines.append("")
                lines.append(f"### [{s.severity.upper()}] {s.category}: {s.title}")
                lines.append("")
                lines.append(f"- **File:** `{s.file}`")
                lines.append(f"- **Recommendation:** {s.suggestion}")
                if s.code_snippet:
                    lines.append("")
                    lines.append("```")
                    lines.append(s.code_snippet)
                    lines.append("```")
                lines.append("")

        lines.append("---")
        lines.append("")
        lines.append("## 📊 Stats")
        lines.append("")
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Model | `{result.stats.get('model_used', 'N/A')}` |")
        lines.append(f"| Files Analyzed | {result.stats.get('files_analyzed', 0)} |")
        lines.append(f"| Risks Found | {result.stats.get('risk_findings', 0)} |")
        lines.append(f"| Suggestions | {result.stats.get('suggestions', 0)} |")
        lines.append(f"| Time | {result.stats.get('elapsed_seconds', 0)}s |")
        lines.append("")
        lines.append("---")
        lines.append("*🤖 Generated by [AI Code Reviewer](https://github.com) — AI-assisted, human-verified required*")
        lines.append("")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # JSON output
    # ------------------------------------------------------------------

    def _render_json(self, result: AnalysisResult) -> str:
        """Generate JSON output for programmatic consumption."""

        def finding_to_dict(f: Finding) -> dict:
            return {
                "severity": f.severity,
                "category": f.category,
                "file": f.file,
                "line": f.line,
                "title": f.title,
                "description": f.description,
                "suggestion": f.suggestion,
                "confidence": f.confidence,
                "code_snippet": f.code_snippet,
            }

        data = {
            "summary": result.summary,
            "findings": [finding_to_dict(f) for f in result.findings],
            "suggestions": [finding_to_dict(s) for s in result.suggestions],
            "stats": result.stats,
            "generated_at": datetime.now().isoformat(),
        }

        return json.dumps(data, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------------
    # Terminal helpers (internal)
    # ------------------------------------------------------------------

    def _render_terminal(self, result: AnalysisResult) -> str:
        """Render for terminal — used when saving terminal output to file."""
        # Build a plain-text version
        lines = []
        lines.append("=" * 60)
        lines.append("AI CODE REVIEW REPORT")
        lines.append("=" * 60)
        lines.append("")
        lines.append("--- SUMMARY ---")
        lines.append(result.summary)
        lines.append("")
        lines.append("--- RISKS ---")
        for f in result.findings:
            icon = SEVERITY_ICONS.get(f.severity, "•")
            lines.append(f"  {icon} [{f.severity.upper()}] [{f.category}] {f.title}")
            lines.append(f"     File: {f.file} | Line: {f.line}")
            lines.append(f"     Fix: {f.suggestion}")
        if not result.findings:
            lines.append("  No risks detected.")
        lines.append("")
        lines.append("--- SUGGESTIONS ---")
        for s in result.suggestions:
            lines.append(f"  [{s.severity.upper()}] [{s.category}] {s.title}")
            lines.append(f"     File: {s.file} | {s.suggestion}")
        if not result.suggestions:
            lines.append("  No suggestions.")
        return "\n".join(lines)

    @staticmethod
    def _pad(text: str, width: int) -> int:
        """Calculate padding for CJK text alignment."""
        # Simple approximation: count wide chars
        wide = sum(1 for ch in text if '一' <= ch <= '鿿'
                   or '　' <= ch <= '〿')
        return wide  # Each wide char is roughly 2x width
