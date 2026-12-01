from evals.evaluate import scores


def test_document_metrics_with_multiple_labels_and_a_miss() -> None:
    ranked_chunks = ["a", "a", "b", "c", "d", "e", "f"]
    assert scores(ranked_chunks, {"b", "f"}) == (0.5, 0.5)
    assert scores(ranked_chunks, {"absent"}) == (0.0, 0.0)
