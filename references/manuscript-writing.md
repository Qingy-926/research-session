# Research manuscript writing and acceptance

For drafting, revising, and finalizing papers, research reviews, and research reports. Coursework reports are outside this skill. This reference adds writing decisions; it does not duplicate execution protocols or authorize experiments.

## Define this delivery

- Local polishing: work within supplied text, preserving numbers, variables, citations, research position, and strength of certainty. Make the actual edits; missing README, Git, or preregistration must not block independent wording work. Polishing does not prove scientific correctness.
- Content revision: locate the current draft, relevant data, and literature; revise reasoning and text and verify affected claims. If only review is requested, return concrete issues and remedies. If modification or improvement is requested, update the authorized original, not merely suggestions or a few examples.
- Formal external research finalization: complete this reference's checks and [independent review](review/independent-review.md) point 3. Local editing is not a new complete submission review; repeated “polishing only” cannot bypass the final gate. A changed controlled version or dependency cannot inherit an old pass.

## Results to full draft

1. Frame one answer to the research question around the strongest supported comparison and its main limitation. In the working copy record one row for each planned result: question, method and analysis set, result ID and source field, unit and denominator, uncertainty and exclusions, figure or table, strongest supported claim.
2. Write methods and results in that order. State what was compared, on which observations, and by how much. Attach the figure or table to its evidence row. Give the information needed to reproduce the comparison and include relevant negative findings. Use the [figure entry](scientific-figures.md) for reproducible figures.
3. Write the other sections from the tested comparison. Introduce the specific gap and objective, discuss the main result against relevant alternatives, and include limitations and appropriate supplements. Write the abstract after checking the full argument. Follow the established author terminology and venue conventions.
4. Run `claim_citation_guard.py` on the working copy's `[[cite:ID]]` and `[[result:ID]]` markers. Open the bound sources and verify each material claim. Fix inconsistent values in the manuscript, figures and tables against the analysis set, numerator, denominator and unit. Keep unresolved evidence in the delivery record and narrow or omit the affected claim in the draft.
5. Revise the actual file section by section. Read the render without the project conversation and check whether the objective, comparison, figures and answer are intelligible. Deliver the editable file and render using the checks below. Record draft status while material facts, target venue or formal review are pending.

Preserve sample definitions, statistics, selection, causal interpretation, and research scope during edits. Resolve material uncertainty about audience, argument or structure under the applicable authorization rules.

## Journal typography and page layout

1. Select the [journal template profile](journal-templates.md) by venue, article type, and stage. Fetch the current author instructions and native template for a named venue. For an unspecified IEEE venue, use the documented IEEE PES Transactions layout for an internal proof and record its provisional status.
2. Make a small role-based style inventory for title, abstract, body, each heading level, caption, table and references. Record font family and face, point size, casing, color and alignment. For each paragraph role, record line spacing (measured baseline spacing for a PDF reference), first-line indent, space before/after, widow/orphan behavior and keep-with-next. Check inherited and directly applied tracking, kerning, scaling and font theme. Use the template's character-spacing settings. Avoid forced letter spreading or shrinking.
3. Record page size, margins, column widths and gutter. Use native headings, editable equations, native captions, and live numbering and cross-references. Place figures at their intended single- or double-column width, with captions within the corresponding measure. With justified text, inspect word gaps and uneven line endings at actual size. Correct layout or wrapping at the source. Keep a heading with its first paragraph and a figure with its caption.
4. Read the rendered file without editor guides. Inspect all pages for font substitution, broken symbols, collisions, inappropriate gaps, headings stranded at a column break and caption/figure splits. Measure representative headings and baseline distances in the rendered PDF and compare them to the template or recorded provisional sample. Deliver the editable file and the checked render.
5. Verify the math font separately from the body font. Compare the selected template, saved equation settings and final render. In both inline and display math, check italic variables versus upright labels, script placement, operators, fractions and equation numbers against the profile. Check display layout again after inserting editable numbering.

For an explicitly selected upstream full-paper example, record the commit and the approved PDF pages, compile the original source in an isolated checkout, and reuse its native class, section inputs, bibliography and figure-placement code in the project working copy. Use the project's own authors, claims, citations and generated result macros. Check page breaks and figure proportions at final size. The [ECG-InterpBench profile](journal-templates.md#ecg-interpbench-acm-latex-proof) documents this route.

## What belongs in the manuscript

Build the narrative around the research question. A paragraph connects necessary evidence, reasoning, and qualifications for its point; vary length and syntax with the argument instead of mechanically announcing and summarizing each paragraph. Comparisons identify objects, conditions, specific differences, and significance. Lists or tables suit methods and genuinely parallel conditions/comparisons; otherwise use connected prose.

Use precise discipline terminology and concrete nouns and verbs, retaining the author's valid conventions. Remove background, repetition, and self-assessment that add no information. Ground broad claims and contrastive phrases in actual relationships and evidence or remove them; these are not banned words. Keep real comparisons, necessary technical expression, and active/passive voice as appropriate.

Keep scientific limitations, untested scope and uncertainty in the manuscript. Put production notes, missing inputs and unresolved evidence IDs in the delivery note. Preserve technical meaning and label incomplete work as a draft.

For example, if only development set D, seed=23, EER 4.3% is available and no independent test was done, one may state that result and that independent validation is pending. If cross-dataset validity is a claim, explicitly state the missing evidence; do not claim generalization is proven. These numbers illustrate wording only and must not enter a real paper.

## Acceptance after revision

Scale checks to the change; do not upgrade every punctuation edit into a full audit.

1. **Argument:** does it answer the research question? For cross-section changes, align the introduction gap/objective, results, discussion contributions, and conclusion; do not add unsupported claims in the conclusion.
2. **Facts:** align variables, sample sizes, split/seed, metric definitions and denominators, figure/table numbers, and text values. Trace results to raw evidence; distinguish observations, mechanistic hypotheses, and causal judgments. Do not make unsupported affirmative generalizations from a negative or single result.
3. **References:** internally classify as source-verified, awaiting external verification, or unconfirmed. Check that references support their claims; do not invent authors, dates, titles, DOI, or pages. Retain citations required for formal papers; do not import coursework rules that add sources only on request.
4. **Artifact:** actually read final text and check semantic changes, terminology, formulas, figures, tables, and necessary layout. For an editable full draft, update figure, table, and equation references in the final editor, save and reopen the working copy, and verify visible numbers and targets. Run the available structural checker and record its exact scope and unresolved errors separately from rendering. Keep production notes out of the manuscript.

Keep verification entry points and gaps. Fix issues within authorization before delivery. When key facts or the finalization gate are unmet, accurately label the output draft, polished passage, or pending verification, not submission-ready final; continue independent parts.

## Multiple agents and course correction

Different chapters, citations, and statistical review can be divided only when current host and authorization permit. The main session checks originals and merges duplicate/conflicting feedback, distinguishing required changes, suggestions, and acceptable material. Subtask opinions do not replace data or fixed §6 reviews. Follow client model selection rules; do not change the specified model merely for independence.

When new instructions arrive, keep still-valid extraction, data preparation, and text; redo only affected parts. Check whether the research population, inclusion, variable definitions, or evidence basis changes. Obtain a decision before changing scientific meaning; restructuring categories does not authorize rerunning experiments.
