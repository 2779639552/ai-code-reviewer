"""
AI-powered code analysis engine.

Handles interaction with the Claude API for intelligent code review.
Implements smart chunking, context management, and structured analysis.
"""

import json
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

from anthropic import Anthropic

from .config import (
    REVIEW_SUGGESTION_PROMPT,
    RISK_ANALYSIS_PROMPT,
    SUMMARY_PROMPT,
    ModelTier,
    ReviewConfig,
    ReviewDepth,
)
from .github_client import FileDiff, PRInfo


# ---------------------------------------------------------------------------
# Structured output schemas (for use with tool_use / structured output)
# ---------------------------------------------------------------------------

# We use prompt engineering with markdown-structured output rather than
# strict JSON schema to give the model flexibility while keeping output
# parseable. The model returns structured markdown that we parse.


@dataclass
class Finding:
    """A single review finding (risk or suggestion)."""

    severity: str  # critical | medium | low
    category: str  # security | bug | performance | maintainability | style
    file: str
    line: str
    title: str
    description: str
    suggestion: str
    confidence: str  # high | medium | low
    code_snippet: str = ""


@dataclass
class AnalysisResult:
    """Complete analysis result for a PR."""

    summary: str
    findings: list[Finding]
    suggestions: list[Finding]
    stats: dict = field(default_factory=dict)


class DiffChunker:
    """Splits large diffs into manageable chunks for LLM context windows.

    Strategy:
    1. Group diffs by file
    2. Each chunk contains max_files_per_chunk files
    3. If a single file is too large, split it with overlap
    4. Always include PR metadata in each chunk for context
    """

    def __init__(self, config: ReviewConfig):
        self.config = config

    def chunk_files(self, files: list[FileDiff]) -> list[list[FileDiff]]:
        """Group files into chunks that fit within the size limit."""
        chunks = []
        current_chunk = []
        current_size = 0

        for f in files:
            file_size = len(f.patch or "")

            # If adding this file exceeds the limit and we already have files,
            # start a new chunk
            if (
                current_chunk
                and (
                    len(current_chunk) >= self.config.max_files_per_chunk
                    or current_size + file_size > self.config.max_diff_size_bytes
                )
            ):
                chunks.append(current_chunk)
                current_chunk = []
                current_size = 0

            # If a single file exceeds the limit, put it alone
            if file_size > self.config.max_diff_size_bytes and not current_chunk:
                chunks.append([f])
                continue

            current_chunk.append(f)
            current_size += file_size

        if current_chunk:
            chunks.append(current_chunk)

        return chunks

    def chunk_diff_text(self, diff_text: str) -> list[str]:
        """Split raw diff text into chunks at file boundaries."""
        if len(diff_text) <= self.config.max_diff_size_bytes:
            return [diff_text]

        chunks = []
        current = []
        current_size = 0

        for line in diff_text.split("\n"):
            current.append(line)
            current_size += len(line) + 1

            # Split at file boundaries (diff --git lines)
            if line.startswith("diff --git ") and current_size > self.config.max_diff_size_bytes:
                # Remove the last file boundary line to keep it for the next chunk
                last_diff_line = current.pop()
                chunks.append("\n".join(current))
                current = [last_diff_line]
                current_size = len(last_diff_line) + 1

        if current:
            chunks.append("\n".join(current))

        return chunks


class AIAnalyzer:
    """AI-powered code analysis using Claude API.

    Design decisions:
    - Model Selection: Sonnet 4.6 is the default — it offers the best
      balance of code understanding quality, speed, and cost for the
      code review use case. Opus 4.8 is available for critical/security
      reviews. Haiku 4.5 serves as a fast pre-filter.
    - Context Strategy: Multi-layered — PR metadata always included,
      files grouped by related changes, with configurable context window.
    - False Positive Control: Confidence scoring, severity grading,
      and explicit instruction to only report substantiated issues.
    """

    def __init__(self, config: ReviewConfig):
        self.config = config
        self.client = Anthropic(api_key=config.anthropic_api_key)
        self.chunker = DiffChunker(config)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def analyze(self, pr: PRInfo, files: list[FileDiff]) -> AnalysisResult:
        """Run complete analysis on a PR."""
        start_time = time.time()

        # Phase 1: Summary (always run, provides overview)
        print("\n📋 Phase 1/3: Generating PR summary...")
        summary = self._generate_summary(pr, files)

        # Phase 2: Risk analysis
        print("🔍 Phase 2/3: Analyzing risks...")
        findings = self._analyze_risks(pr, files)

        # Phase 3: Review suggestions
        if self.config.depth != ReviewDepth.QUICK:
            print("💡 Phase 3/3: Generating review suggestions...")
            suggestions = self._generate_suggestions(pr, files)
        else:
            print("⏭  Phase 3/3: Skipped (quick mode)")
            suggestions = []

        elapsed = time.time() - start_time

        return AnalysisResult(
            summary=summary,
            findings=findings,
            suggestions=suggestions,
            stats={
                "elapsed_seconds": round(elapsed, 1),
                "files_analyzed": len(files),
                "model_used": self.config.model.value,
                "risk_findings": len(findings),
                "suggestions": len(suggestions),
            },
        )

    # ------------------------------------------------------------------
    # Analysis phases
    # ------------------------------------------------------------------

    def _generate_summary(self, pr: PRInfo, files: list[FileDiff]) -> str:
        """Generate a concise PR change summary."""
        diff_content = self._build_diff_for_prompt(files, max_size=60000)

        prompt = SUMMARY_PROMPT.format(
            title=pr.title,
            description=pr.description or "(no description provided)",
            file_count=pr.changed_files,
            additions=pr.additions,
            deletions=pr.deletions,
            diff_content=diff_content,
        )

        return self._call_claude(prompt, max_tokens=1500)

    def _analyze_risks(self, pr: PRInfo, files: list[FileDiff]) -> list[Finding]:
        """Identify potential risks in the code changes."""
        chunks = self.chunker.chunk_files(files)
        all_findings = []

        for i, chunk in enumerate(chunks):
            if len(chunks) > 1:
                print(f"  Analyzing chunk {i + 1}/{len(chunks)} "
                      f"({len(chunk)} files)...")

            diff_content = self._build_diff_for_prompt(chunk)
            prompt = RISK_ANALYSIS_PROMPT.format(
                title=pr.title,
                description=pr.description or "(no description provided)",
                diff_content=diff_content,
            )

            response = self._call_claude(prompt, max_tokens=3000)
            findings = self._parse_findings(response)
            all_findings.extend(findings)

        return all_findings

    def _generate_suggestions(
        self, pr: PRInfo, files: list[FileDiff]
    ) -> list[Finding]:
        """Generate constructive code review suggestions."""
        # Focus on the most-changed files for suggestions
        relevant_files = sorted(
            files,
            key=lambda f: f.additions + f.deletions,
            reverse=True,
        )[:10]

        if not relevant_files:
            return []

        diff_content = self._build_diff_for_prompt(relevant_files, max_size=50000)
        prompt = REVIEW_SUGGESTION_PROMPT.format(
            title=pr.title,
            description=pr.description or "(no description provided)",
            diff_content=diff_content,
        )

        response = self._call_claude(prompt, max_tokens=3000)
        return self._parse_findings(response)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_diff_for_prompt(
        self,
        files: list[FileDiff],
        max_size: int | None = None,
    ) -> str:
        """Build a compact diff representation optimized for LLM context."""
        parts = []
        total_size = 0
        max_size = max_size or self.config.max_diff_size_bytes

        for f in files:
            header = f"\n### {f.status.upper()}: {f.filename} "
            header += f"(+{f.additions} -{f.deletions})"
            patch = f.patch or "(binary file or no diff available)"

            entry = header + "\n" + patch
            entry_size = len(entry)

            if total_size + entry_size > max_size:
                remaining = max_size - total_size
                if remaining > 200:
                    parts.append(entry[:remaining] + "\n... (truncated)")
                else:
                    parts.append(f"\n... ({len(files) - len(parts)} more files truncated)")
                break

            parts.append(entry)
            total_size += entry_size

        if not parts:
            return "(no changes to display)"

        return "\n".join(parts)

    def _call_claude(self, prompt: str, max_tokens: int = 3000) -> str:
        """Call Claude API with retry logic."""
        system_prompt = (
            "You are an expert code reviewer. Be precise, actionable, and honest. "
            "Only report issues you can substantiate from the code provided. "
            "If code is correct, say so. Never fabricate issues. "
            "Use a structured format that is easy to parse."
        )

        for attempt in range(3):
            try:
                message = self.client.messages.create(
                    model=self.config.model.value,
                    max_tokens=max_tokens,
                    system=system_prompt,
                    messages=[{"role": "user", "content": prompt}],
                )

                # Extract text from response
                content = message.content
                text = ""
                for block in content:
                    if hasattr(block, "text"):
                        text += block.text

                return text.strip()

            except Exception as e:
                if attempt == 2:
                    raise RuntimeError(
                        f"Claude API call failed after 3 attempts: {e}"
                    )
                wait = (attempt + 1) * 2
                print(f"  ⚠ API call failed (attempt {attempt + 1}/3), "
                      f"retrying in {wait}s: {e}",
                      file=sys.stderr)
                time.sleep(wait)

        return ""  # unreachable

    def _parse_findings(self, text: str) -> list[Finding]:
        """Parse structured findings from Claude's response.

        Handles the markdown-structured format where findings are listed as:
        - **Severity**: 🔴 Critical
        - **Category**: security
        ...
        """
        findings = []
        if not text:
            return findings

        # Split into individual findings by looking for severity markers
        import re

        # Pattern matches finding blocks starting with severity indicators
        blocks = re.split(
            r"\n(?=(?:###?\s*)?(?:Finding|Issue|Risk|Suggestion)\s*\d*)",
            text,
        )

        # If no clear blocks found, try splitting by severity emoji
        if len(blocks) <= 1:
            blocks = re.split(r"\n(?=[🔴🟡🟢])", text)

        # If still no blocks, treat the whole text as potential findings
        if len(blocks) <= 1:
            blocks = re.split(r"\n(?=- \*\*)", text)

        for block in blocks:
            finding = self._parse_single_finding(block)
            if finding:
                findings.append(finding)

        return findings

    def _parse_single_finding(self, text: str) -> Optional[Finding]:
        """Parse a single finding from a text block."""
        import re

        text = text.strip()
        if not text or len(text) < 20:
            return None

        # Extract fields using regex patterns
        def extract(pattern: str, text: str, group: int = 1) -> str:
            m = re.search(pattern, text, re.IGNORECASE)
            return m.group(group).strip() if m else ""

        severity = extract(r"[*_]*Severity[*_]*\s*:?\s*(?:🔴|🟡|🟢)?\s*(\w+)", text)
        if not severity:
            if "🔴" in text or "critical" in text.lower():
                severity = "critical"
            elif "🟡" in text or "medium" in text.lower():
                severity = "medium"
            elif "🟢" in text or "low" in text.lower():
                severity = "low"
            else:
                severity = "medium"  # default

        category = extract(r"[*_]*Category[*_]*\s*:?\s*(\w+)", text)
        if not category:
            # Infer from text
            tl = text.lower()
            if "secur" in tl:
                category = "security"
            elif "bug" in tl or "crash" in tl or "error" in tl:
                category = "bug"
            elif "perform" in tl or "slow" in tl:
                category = "performance"
            elif "maintain" in tl or "style" in tl or "readab" in tl:
                category = "maintainability"
            else:
                category = "maintainability"

        file_path = extract(r"[*_]*File[*_]\s*:?\s*`?([^\s`\n]+)`?", text)
        line_info = extract(r"[*_]*Line[*_]\s*:?\s*(\S+)", text)

        # Title: first meaningful line or extracted heading
        title = extract(r"[*_]*(?:Issue|Title|Problem)[*_]*\s*:?\s*(.+?)(?:\n|$)", text)
        if not title:
            # Use the first significant line as title
            lines = [l.strip().lstrip("#- *") for l in text.split("\n") if l.strip()]
            title = lines[0] if lines else "Issue found"

        suggestion = extract(
            r"[*_]*Suggestion[*_]*\s*:?\s*(.+?)(?:\n[*_]*Confidence|$)",
            text,
        )
        if not suggestion:
            suggestion = extract(r"[*_]*Recommendation[*_]*\s*:?\s*(.+)", text) or ""

        confidence = extract(r"[*_]*Confidence[*_]*\s*:?\s*(\w+)", text)
        if not confidence:
            confidence = "medium"

        # Extract code snippet if present
        code_snippet = ""
        code_match = re.search(r"```[\w]*\n(.+?)```", text, re.DOTALL)
        if code_match:
            code_snippet = code_match.group(1).strip()

        return Finding(
            severity=severity.lower(),
            category=category.lower(),
            file=file_path or "(unknown)",
            line=line_info or "(see diff)",
            title=title[:200],
            description=text[:500],
            suggestion=suggestion[:500] if suggestion else "Review manually",
            confidence=confidence.lower(),
            code_snippet=code_snippet,
        )
