# Research manuscript writing and acceptance

For drafting, revising, and finalizing papers, research reviews, and research reports. Coursework reports are outside this skill. This reference adds writing decisions; it does not duplicate execution protocols or authorize experiments.

## Define this delivery

- Local polishing: work within supplied text, preserving numbers, variables, citations, research position, and strength of certainty. Make the actual edits; missing README, Git, or preregistration must not block independent wording work. Polishing does not prove scientific correctness.
- Content revision: locate the current draft, relevant data, and literature; revise reasoning and text and verify affected claims. If only review is requested, return concrete issues and remedies. If modification or improvement is requested, update the authorized original, not merely suggestions or a few examples.
- Formal external research finalization: complete this reference's checks and [independent review](independent-review.md) point 3. Local editing is not a new complete submission review; repeated “polishing only” cannot bypass the final gate. A changed controlled version or dependency cannot inherit an old pass.

## Results to full draft

1. Start with the research question, the strongest supported comparison, and the principal limitation. List the figures and tables that answer the question. For each, record the exact run and source fields, sample or resampling unit, metric, uncertainty method, and any exclusions.
2. Use the [scientific figure recipe](scientific-figures.md) to deliver editable sources and checked exports from traceable data. For individual binomial proportions, run the optional Matplotlib helper on `label,successes,total` to draw marginal Wilson intervals:

   ```text
   python <skill-root>/scripts/research_figure.py counts.csv figure-bundle --axis-label Accuracy --width-in 3.5
   ```

   For paired, repeated or clustered observations, use the protocol's analysis and plotting code.
3. Before drafting, build an evidence outline with one row per planned result: question, method or analysis population, result ID, supporting figure or table, and claim boundary. Draft methods and results in that order. Align abstract, introduction, discussion, and conclusion with the comparison actually tested. Deliver the full argument, methods for reproduction, negative findings relevant to the argument, limitations, references and applicable supplement. Keep internal source markers in the working copy. Check `[[cite:ID]]` and `[[result:ID]]` with `claim_citation_guard.py`, then inspect the claim against the actual source and render citations in the output format.
4. Revise one section at a time. Read the rendered manuscript as a reader without the project conversation: locate the objective, reconstruct the comparison, interpret each figure, and check whether the discussion answers the objective. Compare repeated values across the abstract, results, figures, and tables by concept and analysis set. Include numerator, denominator, unit, and source. Repair gaps in the actual manuscript. Apply the target journal template, produce an editable file, and inspect every rendered page. Mark pending scientific review, unresolved evidence or an unspecified journal as draft status in the delivery record. Confirm journal-specific requirements and point 3 before labeling a paper submission-ready.

Follow established journal/school templates and author terminology. Ask under global authorization rules when an undecided audience, language, argument, or structural preference would materially change the product; make ordinary transitions and edits preserving scientific meaning independently. Do not silently change sample definitions, statistics, selection, causal interpretation, or research scope through polishing.

## Journal typography and page layout

1. Select the [journal template profile](journal-templates.md) by venue, article type, and stage. Fetch the current author instructions and native template for a named venue. For an unspecified IEEE venue, use the documented IEEE PES Transactions layout for an internal proof and record its provisional status.
2. Make a small role-based style inventory for title, abstract, body, each heading level, caption, table and references. Record font family and face, point size, casing, color and alignment. For each paragraph role, record line spacing (measured baseline spacing for a PDF reference), first-line indent, space before/after, widow/orphan behavior and keep-with-next. Check inherited and directly applied tracking, kerning, scaling and font theme. Use the template's character-spacing settings. Avoid forced letter spreading or shrinking.
3. Record page size, margins, column widths and gutter. Use native headings, editable equations, native captions, and live numbering and cross-references. Place figures at their intended single- or double-column width, with captions within the corresponding measure. With justified text, inspect word gaps and uneven line endings at actual size. Correct layout or wrapping at the source. Keep a heading with its first paragraph and a figure with its caption.
4. Read the rendered file without editor guides. Inspect all pages for font substitution, broken symbols, collisions, inappropriate gaps, headings stranded at a column break and caption/figure splits. Measure representative headings and baseline distances in the rendered PDF and compare them to the template or recorded provisional sample. Deliver the editable file and the checked render.
5. Verify the math font separately from the body font. Compare the selected template, saved equation settings and final render. In both inline and display math, check italic variables versus upright labels, script placement, operators, fractions and equation numbers against the profile. Check display layout again after inserting editable numbering.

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
