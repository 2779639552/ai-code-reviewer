"""
Command-line interface for the AI Code Reviewer.

Usage:
    ai-review https://github.com/owner/repo/pull/123
    ai-review owner/repo#123
    ai-review owner/repo/pull/123 --depth deep --model opus
    ai-review https://github.com/owner/repo/pull/123 --output markdown -o report.md

Environment variables:
    GITHUB_TOKEN     GitHub personal access token
    ANTHROPIC_API_KEY  Anthropic API key
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

# Fix encoding for Windows terminals that don't support UTF-8
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from . import __version__
from .analyzer import AIAnalyzer
from .config import ModelTier, ReviewConfig, ReviewDepth
from .github_client import GitHubClient
from .reporter import Reporter


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="ai-review",
        description="🤖 AI-powered GitHub PR Code Reviewer",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  ai-review https://github.com/owner/repo/pull/123
  ai-review owner/repo#123 --depth deep
  ai-review owner/repo#123 --model opus --output markdown -o report.md
  ai-review owner/repo#123 --depth quick --model haiku
        """,
    )

    # Positional argument: PR URL
    parser.add_argument(
        "pr_url",
        metavar="PR_URL",
        help="GitHub PR URL (e.g. https://github.com/owner/repo/pull/123 or owner/repo#123)",
    )

    # Model selection
    parser.add_argument(
        "--model", "-m",
        choices=["haiku", "sonnet", "opus"],
        default="sonnet",
        help="AI model tier: haiku (fast/cheap), sonnet (balanced, default), opus (thorough)",
    )

    # Review depth
    parser.add_argument(
        "--depth", "-d",
        choices=["quick", "standard", "deep"],
        default="standard",
        help="Review depth: quick (summary+critical only), standard (default), deep (exhaustive)",
    )

    # Output options
    parser.add_argument(
        "--output", "-o",
        metavar="FILE",
        type=Path,
        help="Save report to file",
    )
    parser.add_argument(
        "--format", "-f",
        choices=["terminal", "markdown", "json"],
        default="terminal",
        help="Output format (default: terminal)",
    )

    # Flags
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable colored output",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose output",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"ai-review {__version__}",
    )

    # Authentication overrides
    parser.add_argument(
        "--github-token",
        help="GitHub personal access token (or set GITHUB_TOKEN env var)",
    )
    parser.add_argument(
        "--api-key",
        help="Anthropic API key (or set ANTHROPIC_API_KEY env var)",
    )

    # Analysis toggles
    parser.add_argument(
        "--no-security",
        action="store_true",
        help="Skip security analysis",
    )
    parser.add_argument(
        "--no-bugs",
        action="store_true",
        help="Skip bug analysis",
    )
    parser.add_argument(
        "--no-performance",
        action="store_true",
        help="Skip performance analysis",
    )

    return parser


def resolve_config(args: argparse.Namespace) -> ReviewConfig:
    """Build ReviewConfig from CLI arguments."""
    model_map = {
        "haiku": ModelTier.FAST,
        "sonnet": ModelTier.BALANCED,
        "opus": ModelTier.THOROUGH,
    }
    depth_map = {
        "quick": ReviewDepth.QUICK,
        "standard": ReviewDepth.STANDARD,
        "deep": ReviewDepth.DEEP,
    }

    config = ReviewConfig(
        model=model_map[args.model],
        depth=depth_map[args.depth],
        output_format=args.format,
        output_file=args.output,
        verbose=args.verbose,
        check_security=not args.no_security,
        check_bugs=not args.no_bugs,
        check_performance=not args.no_performance,
        check_style=args.depth == "deep",
    )

    # Override tokens from CLI
    if args.github_token:
        config.github_token = args.github_token
    if args.api_key:
        config.anthropic_api_key = args.api_key

    return config


def main(argv: Optional[list[str]] = None) -> int:
    """Main entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    # Build config
    config = resolve_config(args)

    # Validate
    issues = config.validate()
    if issues:
        print("\n❌ Configuration errors:\n")
        for issue in issues:
            print(f"  • {issue}")
        print()
        return 1

    reporter = Reporter(use_colors=not args.no_color)

    print("╔══════════════════════════════════════════════════════════╗")
    print("║         🤖 AI Code Reviewer v{:<27}║".format(__version__))
    print("║         Model: {:<9}  Depth: {:<10}            ║".format(
        args.model, args.depth))
    print("╚══════════════════════════════════════════════════════════╝")

    try:
        # Step 1: Parse PR URL
        print(f"\n🔗 Parsing PR URL: {args.pr_url}")
        owner, repo, pr_number = GitHubClient.parse_pr_url(args.pr_url)
        print(f"   Repository: {owner}/{repo}")
        print(f"   PR Number: #{pr_number}")

        # Step 2: Fetch PR data
        print("\n📥 Fetching PR data from GitHub...")
        github = GitHubClient(
            token=config.github_token,
            verbose=config.verbose,
        )

        pr_info = github.get_pr_info(owner, repo, pr_number)
        print(f"   Title: {pr_info.title}")
        print(f"   Author: {pr_info.author}")
        print(f"   Files: {pr_info.changed_files} "
              f"(+{pr_info.additions} -{pr_info.deletions})")
        print(f"   State: {pr_info.state}  |  "
              f"Base: {pr_info.base_branch} ← {pr_info.head_branch}")

        print(f"\n📥 Fetching file diffs...")
        files = github.get_pr_files(owner, repo, pr_number)
        print(f"   Fetched {len(files)} file diffs")

        # Step 3: Run AI analysis
        reporter.print_header(pr_info)

        analyzer = AIAnalyzer(config)
        result = analyzer.analyze(pr_info, files)

        # Step 4: Display results
        reporter.print_summary(result.summary)
        reporter.print_findings(result.findings)
        reporter.print_suggestions(result.suggestions)
        reporter.print_stats(result.stats)

        # Step 5: Save to file if requested
        if config.output_file:
            reporter.output(result, fmt=config.output_format,
                            output_file=config.output_file)

        print(f"\n✅ Review complete!")

    except ValueError as e:
        print(f"\n❌ Invalid input: {e}")
        return 1
    except PermissionError as e:
        print(f"\n❌ Authentication error: {e}")
        return 1
    except RuntimeError as e:
        print(f"\n❌ Error: {e}")
        return 1
    except KeyboardInterrupt:
        print("\n\n⚠ Review cancelled by user.")
        return 130
    except Exception as e:
        print(f"\n❌ Unexpected error: {type(e).__name__}: {e}")
        if config.verbose:
            import traceback
            traceback.print_exc()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
