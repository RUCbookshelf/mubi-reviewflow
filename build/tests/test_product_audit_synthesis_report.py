"""Check analysis versus display units in actual Office forest plot exports."""

from io import BytesIO

import pytest
from docx import Document
from pptx import Presentation

from coscreen.review_analysis import _synthesize_rows
from custom_backend.synthesis_report import build_docx, build_pptx


def _report(measure, model):
    effects = [
        {"study_id": f"S{index}", "result_id": index, "source_key": f"R{index}",
         "measure": measure, "estimate": estimate, "se": se}
        for index, (estimate, se) in enumerate([(-0.3, 0.12), (0.2, 0.18), (0.5, 0.2)], 1)
    ]
    result = _synthesize_rows(effects, measure, model, "normal")
    return {"comparison": "comparison", "outcome": "outcome", "timepoint": "post",
            "measure": measure, "model": model, "ci_method": "normal", "result": result}


def _presentation_text(report):
    return [shape.text for slide in Presentation(BytesIO(build_pptx(report))).slides
            for shape in slide.shapes if shape.has_text_frame]


@pytest.mark.parametrize(("measure", "model"), [("LOGIT_PROP", "random"), ("MD", "fixed")])
def test_word_plots_pooled_estimate_on_study_axis_and_prints_display_units(measure, model):
    report = _report(measure, model)
    result = report["result"]
    doc = Document(BytesIO(build_docx(report)))
    pooled = doc.tables[0].rows[-1].cells
    assert len(doc.tables[0].rows) == 5 and pooled[0].text == "Pooled"
    expected_label = f"{result['pooled']:.4g} ({result['ci_low']:.4g} to {result['ci_high']:.4g})"
    assert pooled[1].text == expected_label

    limits = [result["ci_analysis_low"], result["ci_analysis_high"]]
    if measure == "MD":
        limits.append(0.0)
    for row in result["effects"]:
        limits.extend([row["estimate"] - 1.96 * row["se"], row["estimate"] + 1.96 * row["se"]])
    lower, upper = min(limits), max(limits)
    padding = 0.08 * (upper - lower)

    def axis_index(value):
        return round((value - lower + padding) / (upper - lower + 2 * padding) * 34)

    start = axis_index(result["ci_analysis_low"])
    center = axis_index(result["pooled_analysis"])
    stop = axis_index(result["ci_analysis_high"])
    expected_bar = ["-"] * (stop - start + 1)
    expected_bar = [" "] * start + expected_bar + [" "] * (34 - stop)
    if measure == "MD":
        expected_bar[axis_index(0)] = "|"
    expected_bar[center] = "*"
    assert pooled[2].text == "".join(expected_bar)


def test_report_labels_tau_squared_with_analysis_scale_in_both_office_formats():
    report = _report("LOGIT_PROP", "random")
    doc = Document(BytesIO(build_docx(report)))
    description = next(p.text for p in doc.paragraphs if "on the" in p.text and "τ²" in p.text)
    footer = next(text for text in _presentation_text(report) if "τ²=" in text)
    assert "logit analysis scale" in description and "shown as proportion" not in description
    assert "logit analysis scale" in footer and "shown as proportion" not in footer


def test_unavailable_pooled_coordinates_do_not_produce_a_forest_row():
    report = _report("MD", "fixed")
    report["result"].update(dict.fromkeys(("pooled_analysis", "ci_analysis_low", "ci_analysis_high",
                                          "pooled", "ci_low", "ci_high")))
    doc = Document(BytesIO(build_docx(report)))
    assert [row.cells[0].text for row in doc.tables[0].rows] == ["Study", "S1", "S2", "S3"]
    assert "Pooled" not in _presentation_text(report)


def test_word_report_flags_a_saved_run_marked_for_review():
    report = _report("MD", "fixed")
    report["result"].update({"review_status": "requires_review",
                             "review_reason": "retrieval_changed",
                             "review_marked_at": "2026-12-05T03:16:07+00:00"})
    doc = Document(BytesIO(build_docx(report)))
    note = next(p.text for p in doc.paragraphs if "pending review" in p.text)
    pooled = next(p.text for p in doc.paragraphs if p.text.startswith("MD "))
    assert note == ("The saved analysis inputs are pending review: the study graph "
                    "changed after this run was saved. Reason: retrieval_changed. "
                    "Marked for review at 2026-12-05T03:16:07+00:00.")
    assert "95% CI" in pooled  # the saved estimate itself is unchanged


def test_word_report_shows_no_review_note_without_a_marking():
    for review_fields in ({}, {"review_status": "current", "review_reason": "",
                               "review_marked_at": ""}):
        report = _report("MD", "fixed")
        report["result"].update(review_fields)
        doc = Document(BytesIO(build_docx(report)))
        assert not any("pending review" in p.text for p in doc.paragraphs)


def test_word_report_states_an_unreadable_review_status():
    report = _report("MD", "fixed")
    report["result"].update({"review_status": "unknown", "review_reason": None,
                             "review_marked_at": None, "review_status_unknown": True})
    doc = Document(BytesIO(build_docx(report)))
    note = next(p.text for p in doc.paragraphs if "review status" in p.text)
    assert note == ("The review status of this saved run could not be read "
                    "(unknown, not confirmed current).")
