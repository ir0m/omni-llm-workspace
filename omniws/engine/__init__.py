"""Zero-dependency orchestration primitives: Harness (Layer 1), Loop (Layer 2), and Graph (Layer 3).

Modules in this package stay pure Python and never import FastAPI, Starlette, or `omniws.api`.
"""

from .harness import (
    VERIFY_CONTRACTS_KEY,
    BudgetExceededError,
    BudgetTracker,
    BudgetViolation,
    RunBudget,
    VerifyContract,
    VerifyResult,
    git_state_hash,
    run_verify,
    suggest_verify_contract,
)
from .loop import (
    ChecklistItem,
    ChecklistProgress,
    ChecklistResult,
    LoopBudget,
    LoopEvent,
    LoopResult,
    TurnOutcome,
    VerifyAttempt,
    build_checklist_prompt,
    build_retry_prompt,
    run_checklist_loop,
    run_verify_fix_loop,
)

__all__ = [
    "VERIFY_CONTRACTS_KEY",
    "BudgetExceededError",
    "BudgetTracker",
    "BudgetViolation",
    "ChecklistItem",
    "ChecklistProgress",
    "ChecklistResult",
    "LoopBudget",
    "LoopEvent",
    "LoopResult",
    "RunBudget",
    "TurnOutcome",
    "VerifyAttempt",
    "VerifyContract",
    "VerifyResult",
    "build_checklist_prompt",
    "build_retry_prompt",
    "git_state_hash",
    "run_checklist_loop",
    "run_verify",
    "run_verify_fix_loop",
    "suggest_verify_contract",
]
