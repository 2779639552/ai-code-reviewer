"""
Configuration management for the AI Code Reviewer.

Handles environment variables, model selection, and analysis parameters.
"""

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class ModelTier(Enum):
    """Available model tiers for different analysis needs."""

    FAST = "claude-haiku-4-5-20251001"  # Quick first-pass, low-cost
    BALANCED = "claude-sonnet-4-6"  # Best quality/speed/cost balance (default)
    THOROUGH = "claude-opus-4-8"  # Deep analysis for critical reviews


class ReviewDepth(Enum):
    """Review depth levels controlling analysis thoroughness."""

    QUICK = "quick"  # Summary + high-severity findings only
    STANDARD = "standard"  # Full review with all severity levels
    DEEP = "deep"  # Exhaustive analysis including style and best practices


@dataclass
class ReviewConfig:
    """Configuration for a single review run."""

    # Model selection
    model: ModelTier = ModelTier.BALANCED

    # Review depth
    depth: ReviewDepth = ReviewDepth.STANDARD

    # Analysis flags
    check_security: bool = True
    check_bugs: bool = True
    check_performance: bool = True
    check_maintainability: bool = True
    check_style: bool = False  # Only in DEEP mode by default

    # Context window management
    max_files_per_chunk: int = 5
    max_diff_size_bytes: int = 100_000  # ~25k tokens
    context_lines: int = 5  # Lines of context around diffs

    # Output options
    output_format: str = "terminal"  # terminal | markdown | json
    output_file: Optional[Path] = None
    verbose: bool = False

    # API configuration
    github_token: Optional[str] = field(default_factory=lambda: os.getenv("GITHUB_TOKEN"))
    anthropic_api_key: Optional[str] = field(
        default_factory=lambda: os.getenv("ANTHROPIC_API_KEY")
    )

    def validate(self) -> list[str]:
        """Validate configuration and return list of issues."""
        issues = []
        if not self.github_token:
            issues.append(
                "GITHUB_TOKEN not set. Set it via environment variable "
                "or pass --github-token. Create one at: "
                "https://github.com/settings/tokens (needs 'repo' scope for "
                "private repos, 'public_repo' for public)."
            )
        if not self.anthropic_api_key:
            issues.append(
                "ANTHROPIC_API_KEY not set. Set it via environment variable "
                "or pass --api-key."
            )
        return issues


# Default analysis prompts
SUMMARY_PROMPT = """You are an expert code reviewer analyzing a GitHub Pull Request.

Analyze the following PR diff and produce a structured summary.

## PR Metadata
- Title: {title}
- Description: {description}
- Files Changed: {file_count}
- Additions: +{additions} / Deletions: -{deletions}

## Diff Content
{diff_content}

## Instructions
Provide a concise PR change summary covering:
1. **Overview**: What is the purpose of this PR? (1-2 sentences)
2. **Key Changes**: List the main changes grouped by component/module.
3. **Affected Areas**: Which parts of the codebase are impacted?
4. **Architecture Impact**: Does this PR change any architectural patterns or assumptions?

Keep your response focused and actionable. Avoid generic compliments."""

RISK_ANALYSIS_PROMPT = """You are an expert security and code quality reviewer.

Analyze the following code diff for potential risks and issues.

## PR Context
- Title: {title}
- Description: {description}

## Diff to Analyze
{diff_content}

## Instructions
Identify potential issues in these categories:
1. **🔴 Critical**: Security vulnerabilities, data loss risks, crash-prone code
2. **🟡 Medium**: Logic errors, race conditions, missing error handling, performance regressions
3. **🟢 Low**: Code smells, maintainability concerns, missing tests

For each finding, provide:
- **Severity**: 🔴/🟡/🟢
- **Category**: security | bug | performance | maintainability
- **File & Line**: Where the issue is (if identifiable from the diff)
- **Issue**: Clear description of the problem
- **Suggestion**: Concrete fix recommendation
- **Confidence**: high | medium | low

IMPORTANT: Only report REAL issues you can substantiate from the code. Do NOT fabricate problems.
If the code looks correct, say so rather than inventing issues.
Rate your confidence honestly — use "low" if you're uncertain."""

REVIEW_SUGGESTION_PROMPT = """You are a helpful code reviewer providing actionable feedback.

## PR Context
- Title: {title}
- Description: {description}

## Diff to Analyze
{diff_content}

## Instructions
Generate constructive review suggestions:
1. **Improvements**: Specific code improvements with before/after examples
2. **Best Practices**: Recommendations aligned with language/framework conventions
3. **Testing**: Suggestions for tests that should be added or updated
4. **Nits**: Minor style/formatting suggestions (only if significant)

Format each suggestion as:
- **Type**: improvement | best-practice | testing | nit
- **Priority**: high | medium | low
- **File**: affected file
- **Current**: current code snippet
- **Suggested**: improved code snippet
- **Rationale**: why this change matters

Focus on actionable, specific feedback. Provide actual code snippets, not vague advice."""
