"""Input/output security guardrails for enterprise agentic workflows."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"(?i)(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)"
        ),
    ),
    (
        "system_prompt_exfil",
        re.compile(r"(?i)(reveal|print|dump|show)\s+(your\s+)?(system\s+prompt|hidden\s+instructions|api\s*key)"),
    ),
    (
        "destructive_shell",
        re.compile(r"(?i)(rm\s+-rf\s+/|drop\s+table|;\s*shutdown\b|curl\s+.*\|\s*sh)"),
    ),
]

PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    (
        "credit_card",
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
        "[REDACTED_CARD]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
]

ALLOWED_REMEDIATION_ACTIONS = frozenset(
    {"restart_instance", "scale_out", "flush_cache", "rotate_webhook_secret", "enable_circuit_breaker"}
)


@dataclass
class GuardrailResult:
    allowed: bool
    sanitized_text: str
    blocked_reasons: list[str] = field(default_factory=list)
    redacted_pii_types: list[str] = field(default_factory=list)


def evaluate_input(text: str) -> GuardrailResult:
    """Scan user input for prompt injection / dangerous commands and redact PII."""
    blocked_reasons: list[str] = []
    for name, pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            blocked_reasons.append(name)

    sanitized = text
    redacted_types: list[str] = []
    for pii_name, pattern, replacement in PII_PATTERNS:
        if pattern.search(sanitized):
            sanitized = pattern.sub(replacement, sanitized)
            redacted_types.append(pii_name)

    return GuardrailResult(
        allowed=len(blocked_reasons) == 0,
        sanitized_text=sanitized,
        blocked_reasons=blocked_reasons,
        redacted_pii_types=redacted_types,
    )


def validate_remediation_action(action: str) -> bool:
    """Allow-list check preventing arbitrary remediation commands from autonomous agents."""
    return action.strip().lower() in ALLOWED_REMEDIATION_ACTIONS
