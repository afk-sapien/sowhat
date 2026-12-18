"""Zero-API-key judge subsystem: prepare-apply protocol, prompts, cache, and local CLI adapters."""

from sowhat.judge.cache import DEFAULT_CACHE_PATH, JudgeCache, compute_cache_key
from sowhat.judge.client import (
    ClaudeCLIClient,
    CodexCLIClient,
    GeminiCLIClient,
    JudgeClient,
    MockJudgeClient,
    OpenAICompatClient,
    _extract_json,
    create_client,
    detect_available_cli_providers,
)
from sowhat.judge.passes import run_baseline, run_judge
from sowhat.judge.prompts import PROMPT_VERSION
from sowhat.judge.protocol import (
    ALL_PASSES,
    SKELETON_PASSES,
    JudgeFindingItem,
    JudgeTask,
    JudgeTaskBundle,
    JudgeVerdict,
    apply_judge_verdicts,
    compare_j1_blind,
    prepare_judge_tasks,
)

__all__ = [
    "ALL_PASSES",
    "DEFAULT_CACHE_PATH",
    "PROMPT_VERSION",
    "SKELETON_PASSES",
    "ClaudeCLIClient",
    "CodexCLIClient",
    "GeminiCLIClient",
    "JudgeCache",
    "JudgeClient",
    "JudgeFindingItem",
    "JudgeTask",
    "JudgeTaskBundle",
    "JudgeVerdict",
    "MockJudgeClient",
    "OpenAICompatClient",
    "_extract_json",
    "apply_judge_verdicts",
    "compare_j1_blind",
    "compute_cache_key",
    "create_client",
    "detect_available_cli_providers",
    "prepare_judge_tasks",
    "run_baseline",
    "run_judge",
]
