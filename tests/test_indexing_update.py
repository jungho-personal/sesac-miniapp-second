from indexing.update import DEV, PROD, main, steps


def recorder(results=None):
    """인덱싱을 실제로 돌리지 않고, 어느 스키마에 어떤 인자로 불렸는지만 적는다."""
    calls, results = [], dict(results or {})

    def run_fn(schema, argv):
        calls.append((schema, list(argv)))
        return results.get((schema, "--dry-run" in argv), 0)

    return calls, run_fn


def test_steps_index_dev_first_then_prod_reusing_parsed_result():
    assert steps() == [(DEV, []), (PROD, ["--reuse-parsed-from", DEV])]
    assert (DEV, PROD) == ("review_dev", "review")


def test_steps_pass_only_through():
    assert steps(only="13일차 예시.pdf") == [
        (DEV, ["--only", "13일차 예시.pdf"]),
        (PROD, ["--reuse-parsed-from", DEV, "--only", "13일차 예시.pdf"]),
    ]


def test_dry_run_only_previews_both_schemas(capsys):
    calls, run_fn = recorder()
    assert main(["--dry-run"], run_fn=run_fn, summary_fn=lambda s: "요약") == 0
    assert calls == [(DEV, ["--dry-run"]), (PROD, ["--reuse-parsed-from", DEV, "--dry-run"])]


def test_yes_previews_then_indexes_dev_then_prod_and_prints_summary(capsys):
    calls, run_fn = recorder()
    assert main(["--yes"], run_fn=run_fn, summary_fn=lambda s: f"{s} 요약") == 0
    assert [(s, "--dry-run" in a) for s, a in calls] == [(DEV, True), (PROD, True), (DEV, False), (PROD, False)]
    out = capsys.readouterr().out
    assert "review 요약" in out and "배포는 필요 없습니다" in out


def test_prod_is_not_touched_when_dev_fails(capsys):
    calls, run_fn = recorder({(DEV, False): 1})
    assert main(["--yes"], run_fn=run_fn, summary_fn=lambda s: "요약") == 1
    assert (PROD, ["--reuse-parsed-from", DEV]) not in calls
    assert "운영에는 넣지 않았습니다" in capsys.readouterr().out


def test_answering_no_changes_nothing(capsys):
    calls, run_fn = recorder()
    assert main([], run_fn=run_fn, summary_fn=lambda s: "요약", ask_fn=lambda q: "n") == 0
    assert all("--dry-run" in a for _, a in calls)
    assert "그만둡니다" in capsys.readouterr().out


def test_answering_yes_runs(capsys):
    calls, run_fn = recorder()
    assert main([], run_fn=run_fn, summary_fn=lambda s: "요약", ask_fn=lambda q: "y") == 0
    assert (PROD, ["--reuse-parsed-from", DEV]) in calls


def test_stops_when_preview_fails():
    calls, run_fn = recorder({(DEV, True): 1})
    assert main(["--yes"], run_fn=run_fn, summary_fn=lambda s: "요약") == 1
    assert calls == [(DEV, ["--dry-run"])]
