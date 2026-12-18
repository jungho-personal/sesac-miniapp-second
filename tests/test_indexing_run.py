from indexing.run import plan_actions


def test_plan_actions():
    files = {"a.pdf": "h1", "b.pdf": "h2-new", "c.pdf": "h3"}
    existing = {"a.pdf": "h1", "b.pdf": "h2-old"}
    assert plan_actions(files, existing) == {"a.pdf": "skip", "b.pdf": "replace", "c.pdf": "add"}


def test_plan_actions_rebuild_replaces_everything():
    files = {"a.pdf": "h1", "c.pdf": "h3"}
    assert plan_actions(files, {"a.pdf": "h1"}, rebuild=True) == {"a.pdf": "replace", "c.pdf": "add"}
