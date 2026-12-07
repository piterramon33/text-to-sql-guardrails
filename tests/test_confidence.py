from t2sql.confidence import Signals, score


def test_clean_signals_keep_model_score() -> None:
    c = score(Signals(model_score=0.9, sandbox_rows=10, plan_rows=10), threshold=0.7)
    assert c.score == 0.9
    assert c.reasons[-1].endswith("auto-run")


def test_penalties_stack_and_explain_themselves() -> None:
    c = score(
        Signals(model_score=0.9, assumptions=2, guardrail_warnings=1, repairs=1, sandbox_rows=0),
        threshold=0.7,
    )
    # 0.9 - 0.10 (assumptions) - 0.25 (columns) - 0.15 (repair) - 0.10 (no rows)
    assert c.score == 0.3
    assert len(c.reasons) == 6
    assert c.reasons[-1].endswith("needs confirmation")


def test_assumption_penalty_is_capped() -> None:
    c = score(Signals(model_score=0.9, assumptions=10, sandbox_rows=1), threshold=0.5)
    assert c.score == 0.75


def test_score_is_clamped() -> None:
    c = score(Signals(model_score=0.1, guardrail_warnings=1, repairs=2), threshold=0.5)
    assert c.score == 0.0


def test_large_plan_is_flagged() -> None:
    c = score(Signals(model_score=0.9, plan_rows=1_000_000, max_rows=500), threshold=0.5)
    assert c.score == 0.85
