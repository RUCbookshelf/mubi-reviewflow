# -*- coding: utf-8 -*-
"""Randomised checks of the PRISMA form rules.

Three properties, none of them tied to one hand-written scenario:

1. Oracle: for every generated form, ``validate`` reports exactly the rule
   tokens a separate rule table computes from the same form.
2. Scale: multiplying every count of a form by the same positive integer
   changes no rule outcome — the rules are ratios between counts, not
   absolute sizes.
3. Locality: changing one field of a form can only turn rules on or off that
   read that field.

Forms are built as consistent chains and then perturbed in a few places, so
most of them are close to valid and the violations are sparse and meaningful.
A failure prints the seed and the form; ``REVIEWFLOW_PRISMA_FORM_SEEDS`` sets
how many seeds run (default 40).
"""
from __future__ import annotations

import dataclasses
import os
import random
import unittest

from coscreen.stats.prisma_form import (
    DB_SOURCE_TYPES, OTHER_SOURCE_TYPES, REVIEW_MODES, SOURCES_SCOPES,
    IdentifiedRow, PrismaFormData, ReasonRow, validate)

SEEDS = int(os.environ.get("REVIEWFLOW_PRISMA_FORM_SEEDS", "40"))
FORMS_PER_SEED = 25
COUNT_FIELDS = (
    "duplicates_removed", "automation_ineligible", "removed_other",
    "records_screened", "records_excluded_screening", "reports_sought_db",
    "reports_not_retrieved_db", "reports_assessed_db", "studies_included",
    "reports_of_included_studies", "reports_sought_other",
    "reports_not_retrieved_other", "reports_assessed_other",
    "previous_studies", "previous_reports", "new_studies", "new_reports",
    "total_studies", "total_reports",
)
OPTIONAL_COUNTS = ("human_excluded_n", "automation_excluded_n",
                   "studies_included_meta_analysis")
RULES_READING = {
    "review_mode": {"FORM", "R5", "R7", "R8", "R11", "R14", "R14W"},
    "sources_scope": {"FORM", "R1", "R5", "R5B", "R6", "R8", "R12", "R4B"},
    "identified_rows_db": {"R1", "R2", "R9"},
    "identified_rows_other": {"R1", "R2", "R9"},
    "duplicates_removed": {"R2", "R9", "R12"},
    "automation_ineligible": {"R2", "R9", "R10W", "R12"},
    "removed_other": {"R2", "R9", "R12"},
    "records_screened": {"R2", "R3", "R9"},
    "records_excluded_screening": {"R3", "R9", "R10W", "R13", "R13W"},
    "screening_exclusion_reasons": {"R13", "R13W"},
    "reports_sought_db": {"R3", "R4", "R9"},
    "reports_not_retrieved_db": {"R4", "R9", "R12"},
    "reports_assessed_db": {"R4", "R5", "R8", "R9"},
    "exclusion_reasons_db": {"R5", "R8"},
    "exclusion_reasons_other": {"R5", "R5B", "R8"},
    "reports_sought_other": {"R4B", "R9"},
    "reports_not_retrieved_other": {"R4B", "R9", "R12"},
    "reports_assessed_other": {"R4B", "R5", "R5B", "R8", "R9"},
    "reports_of_included_studies": {"R5", "R7", "R8", "R9", "R14", "R14W"},
    "studies_included": {"R7", "R9", "R11", "R14", "R14W"},
    "previous_studies": {"R7", "R9", "R14", "R14W"},
    "previous_reports": {"R7", "R9", "R14", "R14W"},
    "new_studies": {"R7", "R9", "R14", "R14W"},
    "new_reports": {"R5", "R7", "R8", "R9", "R14", "R14W"},
    "total_studies": {"R7", "R9", "R14", "R14W"},
    "total_reports": {"R7", "R9", "R14", "R14W"},
    "human_excluded_n": {"R9", "R10W"},
    "automation_excluded_n": {"R9", "R10W"},
    "studies_included_meta_analysis": {"R9", "R11"},
}


# -- generators ---------------------------------------------------------------
def consistent_form(rng: random.Random) -> PrismaFormData:
    """A form whose database column closes from identification to inclusion."""
    def split(total: int, parts: int) -> list[int]:
        cuts = sorted(rng.randint(0, total) for _ in range(parts - 1))
        return [b - a for a, b in zip([0, *cuts], [*cuts, total])]

    identified = rng.randint(1, 60)
    duplicates, automation, other_removed = split(rng.randint(0, identified), 3)
    screened = identified - duplicates - automation - other_removed
    excluded_screening = rng.randint(0, screened)
    sought = screened - excluded_screening
    not_retrieved = rng.randint(0, sought)
    assessed = sought - not_retrieved
    reasons = []
    if assessed and rng.random() < 0.7:
        names = rng.sample(["wrong population", "wrong design", "no outcome data",
                            "not retrievable", "duplicate report"], rng.randint(1, min(3, assessed)))
        weights = [max(1, share) for share in split(max(assessed // 2, 1), len(names))]
        reasons = [ReasonRow(name, weight) for name, weight in zip(names, weights)]
        overflow = sum(row.n for row in reasons) - assessed
        while overflow > 0:  # keep the reasons within the assessed count
            row = rng.choice(reasons)
            if row.n > 1:
                row.n -= 1
                overflow -= 1
            elif len(reasons) > 1:
                reasons.remove(row)
    included_reports = assessed - sum(row.n for row in reasons)
    form = PrismaFormData(
        review_mode="new", sources_scope="db_reg",
        identified_rows_db=[IdentifiedRow(rng.choice(DB_SOURCE_TYPES), f"Source {index}", count)
                            for index, count in enumerate(split(identified, rng.randint(1, 3)), 1)
                            if count or rng.random() < 0.5],
        duplicates_removed=duplicates, automation_ineligible=automation,
        removed_other=other_removed, records_screened=screened,
        records_excluded_screening=excluded_screening,
        reports_sought_db=sought, reports_not_retrieved_db=not_retrieved,
        reports_assessed_db=assessed, exclusion_reasons_db=reasons,
        reports_of_included_studies=included_reports,
        studies_included=rng.randint(0, included_reports) if included_reports else 0)
    if rng.random() < 0.5 and excluded_screening:
        names = rng.sample(["out of scope", "wrong language", "animal study"],
                           rng.randint(1, min(3, excluded_screening)))
        weights = [max(1, share) for share in split(max(excluded_screening // 2, 1), len(names))]
        form.screening_exclusion_reasons = [ReasonRow(name, weight)
                                            for name, weight in zip(names, weights)]
        overflow = sum(row.n for row in form.screening_exclusion_reasons) - excluded_screening
        while overflow > 0:
            row = rng.choice(form.screening_exclusion_reasons)
            if row.n > 1:
                row.n -= 1
                overflow -= 1
            elif len(form.screening_exclusion_reasons) > 1:
                form.screening_exclusion_reasons.remove(row)
    if rng.random() < 0.5:
        form.sources_scope = "db_reg_other"
        other_sought = rng.randint(0, 40)
        other_not_retrieved = rng.randint(0, other_sought)
        other_assessed = other_sought - other_not_retrieved
        form.identified_rows_other = [IdentifiedRow(rng.choice(OTHER_SOURCE_TYPES), "Website", 25)]
        form.reports_sought_other = other_sought
        form.reports_not_retrieved_other = other_not_retrieved
        form.reports_assessed_other = other_assessed
        if other_assessed:
            form.exclusion_reasons_other = [ReasonRow("wrong population",
                                                      rng.randint(1, other_assessed))]
        form.reports_of_included_studies += other_assessed - sum(
            row.n for row in form.exclusion_reasons_other)
        form.studies_included = min(form.studies_included, form.reports_of_included_studies)
    if rng.random() < 0.3:
        form.review_mode = "updated"
        form.previous_studies, form.previous_reports = 4, 5
        form.new_studies = form.studies_included
        form.new_reports = form.reports_of_included_studies
        form.total_studies = form.previous_studies + form.new_studies
        form.total_reports = form.previous_reports + form.new_reports
        form.studies_included = form.total_studies
        form.reports_of_included_studies = form.total_reports
    elif rng.random() < 0.2:
        form.review_mode = "dta"
        form.studies_included_meta_analysis = rng.randint(0, form.studies_included)
    if rng.random() < 0.3:
        form.human_excluded_n = rng.randint(0, form.records_excluded_screening)
        form.automation_excluded_n = form.records_excluded_screening - form.human_excluded_n
    return form


def perturbations(rng: random.Random) -> list:
    """Zero to two single-field edits, chosen from the ways a form can go wrong."""
    edits = []
    for _ in range(rng.choice([0, 0, 1, 1, 1, 2])):
        kind = rng.choice(["count", "count", "count", "optional", "source_row", "reason_row",
                           "screening_row", "scope", "mode", "footnote"])
        if kind == "count":
            name = rng.choice(COUNT_FIELDS)
            delta = rng.choice([-30, -7, -3, -1, 1, 3, 7, 30])
            edits.append((name, lambda form, name=name, delta=delta: dataclasses.replace(
                form, **{name: getattr(form, name) + delta})))
        elif kind == "optional":
            name = rng.choice(OPTIONAL_COUNTS)
            value = rng.choice([None, None, 0, 1, 5, 99, -1])
            edits.append((name, lambda form, name=name, value=value: dataclasses.replace(
                form, **{name: value})))
        elif kind == "source_row":
            which = rng.choice(["identified_rows_db", "identified_rows_other"])
            rows = {"identified_rows_db": [IdentifiedRow("database", "", 0)],
                    "identified_rows_other": [IdentifiedRow("journal", "Name", -2)]}[which]
            edits.append((which, lambda form, which=which, rows=rows: dataclasses.replace(
                form, **{which: [*getattr(form, which), *rows]})))
        elif kind in ("reason_row", "screening_row"):
            which = {"reason_row": rng.choice(
                ["exclusion_reasons_db", "exclusion_reasons_other"]),
                "screening_row": "screening_exclusion_reasons"}[kind]
            row = rng.choice([ReasonRow("", 3), ReasonRow("wrong population", 0),
                              ReasonRow("   ", 0), ReasonRow("extra", -1)])
            edits.append((which, lambda form, which=which, row=row: dataclasses.replace(
                form, **{which: [*getattr(form, which), row]})))
        elif kind == "scope":
            scope = rng.choice([*SOURCES_SCOPES, "both"])
            edits.append(("sources_scope", lambda form, scope=scope: dataclasses.replace(
                form, sources_scope=scope)))
        elif kind == "mode":
            mode = rng.choice([*REVIEW_MODES, "mixed"])
            edits.append(("review_mode", lambda form, mode=mode: dataclasses.replace(
                form, review_mode=mode)))
        else:
            name = rng.choice(["human_excluded_n", "automation_excluded_n"])
            value = rng.choice([None, rng.randint(0, 50)])
            edits.append((name, lambda form, name=name, value=value: dataclasses.replace(
                form, **{name: value})))
    return edits


def scaled(form: PrismaFormData, factor: int) -> PrismaFormData:
    changes = {name: getattr(form, name) * factor for name in COUNT_FIELDS}
    changes.update({name: None if getattr(form, name) is None
                    else getattr(form, name) * factor for name in OPTIONAL_COUNTS})
    for name in ("identified_rows_db", "identified_rows_other"):
        changes[name] = [dataclasses.replace(row, n=row.n * factor)
                         for row in getattr(form, name)]
    for name in ("exclusion_reasons_db", "exclusion_reasons_other",
                 "screening_exclusion_reasons"):
        changes[name] = [dataclasses.replace(row, n=row.n * factor)
                         for row in getattr(form, name)]
    return dataclasses.replace(form, **changes)


# -- the separate rule table --------------------------------------------------
def tokens(result) -> dict[str, list[str]]:
    return {name: sorted(issue.rule for issue in getattr(result, name))
            for name in ("errors", "warnings", "hints")}


def reference(form: PrismaFormData) -> dict[str, list[str]]:
    """Rule tokens computed from the rule statements, independently of ``validate``."""
    out = {"errors": [], "warnings": [], "hints": []}
    other = form.sources_scope == "db_reg_other"
    updated, dta = form.review_mode == "updated", form.review_mode == "dta"
    live_sources = lambda rows: [row for row in rows  # noqa: E731
                                 if (row.name or "").strip() or row.n != 0]
    live_reasons = lambda rows: [row for row in rows  # noqa: E731
                                 if (row.reason or "").strip() or row.n != 0]
    rows_db = live_sources(form.identified_rows_db)
    rows_other = live_sources(form.identified_rows_other) if other else []
    total = lambda rows: sum(row.n for row in rows)  # noqa: E731
    sum_db, sum_other = total(rows_db), total(rows_other)
    removed = form.duplicates_removed + form.automation_ineligible + form.removed_other

    if form.review_mode not in REVIEW_MODES:
        out["errors"].append("FORM")
    if form.sources_scope not in SOURCES_SCOPES:
        out["errors"].append("FORM")
    # R1: every column lists at least one source; types legal, names filled, n >= 0
    for rows, allowed in [(rows_db, DB_SOURCE_TYPES)] + (
            [(rows_other, OTHER_SOURCE_TYPES)] if other else []):
        for row in rows:
            if row.source_type not in allowed:
                out["errors"].append("R1")
            if not (row.name or "").strip():
                out["errors"].append("R1")
            if row.n < 0:
                out["errors"].append("R1")
    if not rows_db:
        out["errors"].append("R1")
    if other and not rows_other:
        out["errors"].append("R1")
    if sum_db == 0 and sum_other == 0:
        out["warnings"].append("R1")
    # R2 / R3 / R4: each box is the previous box minus what left it
    if form.records_screened != sum_db - removed:
        out["errors"].append("R2")
    if form.reports_sought_db != form.records_screened - form.records_excluded_screening:
        out["errors"].append("R3")
    if form.reports_assessed_db != form.reports_sought_db - form.reports_not_retrieved_db:
        out["errors"].append("R4")
    if other and form.reports_assessed_other != (
            form.reports_sought_other - form.reports_not_retrieved_other):
        out["errors"].append("R4B")
    # R5: assessed minus itemised exclusions is the number of included reports
    reasons_db = live_reasons(form.exclusion_reasons_db)
    reasons_other = live_reasons(form.exclusion_reasons_other) if other else []
    sum_reasons = total(reasons_db) + total(reasons_other)
    assessed = form.reports_assessed_db + (form.reports_assessed_other if other else 0)
    target = form.new_reports if updated else form.reports_of_included_studies
    if target != assessed - sum_reasons:
        out["errors"].append("R5")
    if total(reasons_db) > form.reports_assessed_db:
        out["errors"].append("R5")
    if other and total(reasons_other) > form.reports_assessed_other:
        out["errors"].append("R5B")
    if other:
        out["warnings"].append("R6")
    # R7: an updated review adds the previous version to the new studies
    if updated:
        if form.total_studies != form.previous_studies + form.new_studies:
            out["errors"].append("R7")
        if form.total_reports != form.previous_reports + form.new_reports:
            out["errors"].append("R7")
        if form.studies_included != form.total_studies:
            out["errors"].append("R7")
        if form.reports_of_included_studies != form.total_reports:
            out["errors"].append("R7")
    # R8: reason rows are filled, distinct and count at least one; exclusions
    # need at least one reason
    for rows in [reasons_db, *([reasons_other] if other else [])]:
        seen = set()
        for row in rows:
            reason = (row.reason or "").strip()
            if not reason:
                out["errors"].append("R8")
            if reason in seen:
                out["errors"].append("R8")
            seen.add(reason)
            if row.n < 1:
                out["errors"].append("R8")
    if assessed - target > 0 and sum_reasons == 0:
        out["errors"].append("R8")
    # R9: no negative count; no removal row above the identified total
    for name in (*COUNT_FIELDS, *OPTIONAL_COUNTS):
        value = getattr(form, name)
        if value is not None and value < 0:
            out["errors"].append("R9")
    for value in (form.duplicates_removed, form.automation_ineligible, form.removed_other):
        if value > sum_db:
            out["errors"].append("R9")
    # R10W: the human / automation split is advisory
    human, auto = form.human_excluded_n, form.automation_excluded_n
    if (human is None) != (auto is None):
        out["warnings"].append("R10W")
    elif human is not None and auto is not None and human + auto != form.records_excluded_screening:
        out["warnings"].append("R10W")
    if human is None and auto is None and form.automation_ineligible > 0:
        out["warnings"].append("R10W")
    # R11: a diagnostic review cannot meta-analyse more studies than it includes
    if dta and form.studies_included_meta_analysis is not None and not (
            0 <= form.studies_included_meta_analysis <= form.studies_included):
        out["errors"].append("R11")
    # R12: grey boxes
    if form.duplicates_removed == 0 and form.automation_ineligible == 0 and form.removed_other == 0:
        out["hints"].append("R12")
    if form.reports_not_retrieved_db == 0:
        out["hints"].append("R12")
    if other and form.reports_not_retrieved_other == 0:
        out["hints"].append("R12")
    # R13: itemised first-screening reasons must add up to the excluded records
    screening = live_reasons(form.screening_exclusion_reasons)
    sum_screening = total(screening)
    if sum_screening > 0 and sum_screening != form.records_excluded_screening:
        out["errors"].append("R13")
    elif sum_screening == 0 and form.records_excluded_screening > 0:
        out["warnings"].append("R13W")
    seen = set()
    for row in screening:
        reason = (row.reason or "").strip()
        if not reason:
            out["errors"].append("R13")
        if reason in seen:
            out["errors"].append("R13")
        seen.add(reason)
        if row.n < 1:
            out["errors"].append("R13")
    # R14: studies cannot outnumber reports unless a report covers several
    pairs = (("previous_studies", "previous_reports"), ("new_studies", "new_reports"),
             ("total_studies", "total_reports")) if updated else (
             ("studies_included", "reports_of_included_studies"),)
    for studies_field, reports_field in pairs:
        studies, reports = getattr(form, studies_field), getattr(form, reports_field)
        if studies > reports:
            out["errors" if reports <= 0 else "warnings"].append(
                "R14" if reports <= 0 else "R14W")
        elif studies == 0 and reports > 0:
            out["warnings"].append("R14")
    return {name: sorted(values) for name, values in out.items()}


# -- the properties -----------------------------------------------------------
class PrismaFormPropertyTests(unittest.TestCase):
    def _check_form(self, rng: random.Random, form: PrismaFormData) -> None:
        dumped = dataclasses.asdict(form)
        self.assertEqual(reference(form), tokens(validate(form)), dumped)
        for factor in (2, 3, 7):
            self.assertEqual(tokens(validate(form)), tokens(validate(scaled(form, factor))),
                             {**dumped, "scaled_by": factor})
        for name, edit in perturbations(rng):
            changed = edit(form)
            before = set(sum(tokens(validate(form)).values(), []))
            after = set(sum(tokens(validate(changed)).values(), []))
            self.assertLessEqual(before ^ after, RULES_READING[name],
                                 {"field": name, "form": dumped,
                                  "changed": dataclasses.asdict(changed)})
            self.assertEqual(reference(changed), tokens(validate(changed)),
                             {"field": name, "form": dataclasses.asdict(changed)})

    def test_random_forms_match_the_rule_table(self):
        for seed in range(SEEDS):
            for index in range(FORMS_PER_SEED):
                rng = random.Random(seed * 1009 + index)
                form = consistent_form(rng)
                edits = perturbations(rng)
                with self.subTest(seed=seed):
                    self._check_form(rng, form)
                for name, edit in edits:
                    with self.subTest(seed=seed, perturbed=name):
                        self._check_form(rng, edit(form))

    def test_generated_forms_reach_every_rule(self):
        """The generator is worth something only if it touches each rule."""
        seen = set()
        for seed in range(SEEDS):
            for index in range(FORMS_PER_SEED):
                rng = random.Random(seed * 1009 + index)
                form = consistent_form(rng)
                for _, edit in perturbations(rng):
                    seen.update(sum(tokens(validate(edit(form))).values(), []))
                seen.update(sum(tokens(validate(form)).values(), []))
        self.assertEqual([], sorted({"FORM", "R1", "R2", "R3", "R4", "R4B", "R5", "R5B", "R6",
                                     "R7", "R8", "R9", "R10W", "R11", "R12", "R13", "R13W",
                                     "R14", "R14W"} - seen), "rules the generator never reaches")


if __name__ == "__main__":
    unittest.main()
