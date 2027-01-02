"""Record eval runs in a local MLflow store. Nothing leaves this machine."""

import hashlib
import os
from pathlib import Path

from . import agent, figures, keywords, meaning, tools
from .config import Settings

EXPERIMENT = "search-monkey"


def _digest(*texts: str) -> str:
    return hashlib.sha256("\x00".join(texts).encode()).hexdigest()[:12]


def parameters(
    settings: Settings, questions_file: Path, corpus: list[str], question_ids: list[str]
) -> dict:
    """What could change the scores, so that two runs can be compared fairly."""
    source = sorted(Path(__file__).parent.glob("*.py"))
    return {
        "provider": settings.provider,
        "model": settings.model,
        "think": settings.think,
        "num_ctx": settings.num_ctx,
        "max_tool_calls": settings.max_tool_calls,
        "max_read_chars": settings.max_read_chars,
        "keywords": settings.keywords,
        "pictures": figures.reader_id(settings) if settings.vision_model else "",
        "keyword_prompt_sha": _digest(keywords.PROMPT),
        "prompt_sha": _digest(agent.system_prompt(settings.search), str(tools.specs(settings.search))),
        "code_sha": _digest(*(path.read_text() for path in source)),
        "questions_sha": _digest(questions_file.read_text()),
        "subset_sha": _digest(*sorted(question_ids)),
        "questions": len(question_ids),
        "documents": len(corpus),
        "corpus_sha": _digest(*sorted(corpus)),
        # Left out for search by words, so that such runs compare with those from before there was a choice.
        **({"search": f"{settings.search}, {meaning.model_id(settings)}"} if settings.search != "words" else {}),
        # The same for these, which only the tuner changes.
        **({"results": settings.finding.results} if settings.finding.results else {}),
        **({"size": settings.finding.size} if settings.finding.size and settings.search != "words" else {}),
        # What the agent knows about its subject, in full, so that a comparison can show it.
        **({"about": settings.about} if settings.about else {}),
        **({"notes": "\n".join(text for _, text in settings.notes)} if settings.notes else {}),
        **({"skills": "\n".join(f"{one.name}\n{one.when}\n{one.steps}" for one in settings.skills)} if settings.skills else {}),
        **({"widen": settings.finding.widen} if settings.finding.widen and settings.search == "words" else {}),
    }


def log_run(data_dir: Path, name: str, params: dict, summary: dict, files: list[Path]) -> None:
    """Raises ImportError if MLflow is not installed."""
    # MLflow reports usage to its makers unless told not to; set before importing it.
    os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"
    os.environ["DO_NOT_TRACK"] = "true"
    os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    import mlflow

    data_dir = data_dir.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{data_dir / 'mlflow.db'}")
    if mlflow.get_experiment_by_name(EXPERIMENT) is None:
        mlflow.create_experiment(EXPERIMENT, (data_dir / "mlartifacts").as_uri())
    mlflow.set_experiment(EXPERIMENT)

    with mlflow.start_run(run_name=name):
        mlflow.log_params(params)
        metrics = {k: v for k, v in summary.items() if isinstance(v, (int, float))}
        for cause, count in summary["causes"].items():
            metrics[f"cause {cause.replace(',', '')}"] = count
        mlflow.log_metrics(metrics)
        mlflow.log_text(agent.system_prompt("meaning" if "search" in params else "words"), "system_prompt.txt")
        for path in files:
            mlflow.log_artifact(str(path))
