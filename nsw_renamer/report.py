from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class VerifyResult:
    path: Path
    expected: str | None = None
    error: str | None = None

    @property
    def matches(self) -> bool:
        return self.error is None and self.expected == self.path.name


def summarize(results: list[VerifyResult]) -> str:
    matches = sum(result.matches for result in results)
    errors = sum(result.error is not None for result in results)
    return f"{matches} match, {len(results) - matches - errors} mismatch, {errors} error"


def format_report(results: list[VerifyResult]) -> str:
    mismatches = [result for result in results if result.error is None and not result.matches]
    errors = [result for result in results if result.error is not None]
    matches = [result for result in results if result.matches]
    lines = [f"nsw-renamer verify report, {datetime.now():%Y-%m-%d %H:%M}", summarize(results), ""]
    lines += [f"== MISMATCH ({len(mismatches)}) =="]
    for result in mismatches:
        lines += [str(result.path), f"  expected: {result.expected}"]
    lines += ["", f"== ERROR ({len(errors)}) =="]
    for result in errors:
        lines += [str(result.path), f"  error: {result.error}"]
    lines += ["", f"== MATCH ({len(matches)}) =="]
    lines += [str(result.path) for result in matches]
    return "\n".join(lines) + "\n"
