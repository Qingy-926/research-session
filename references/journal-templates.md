# Journal template profiles

Select a profile by venue, article type, submission stage, and native format. Use a working copy of the publisher's current template or class for submission. A published PDF can serve as a visual reference for a provisional proof.

## Profile record

Keep the manuscript source, bibliography, stable exhibit IDs, and figure sources independent of the profile. Maintain one project-local record per `venue / article-type / stage / format`. To change venues, select or add a profile and regenerate from the shared manuscript source.

| Record | Values to capture |
|---|---|
| Identity | Venue, article type, stage, native format, official guidance URL, template revision or access date, hash, and verified/provisional status |
| Page layout | Paper size, margins, section and column flow, title and abstract placement, column width and gap, exhibit widths |
| Typography | Title, abstract, body, every used heading level, caption, table, reference, and inline-code styles. Record font, size, face, alignment, indent, case, spacing before and after, line spacing, tracking, character scale, and keep rules. Set fonts explicitly by role, remove unintended theme-font dependencies, and verify the fonts in the rendered output. Distinguish inherited settings from direct formatting. |
| Mathematics | Math font or LaTeX font package for the native template, base size, upright and italic roles, inline and display layout, large operators and limits, and equation number placement |
| Numbering | Heading levels, figure and table labels and caption placement, equation numbers and in-text cross-reference forms, citation style and bibliography order |
| Figure output | Required format, effective DPI at physical placement width, lettering, units, and accessible encodings. In Word, embed vector sources with high-resolution PNG fallbacks, disable automatic picture compression, and inspect the Word-exported PDF at placement size. |
| Verification | Rendered page list, measured style and geometry, saved-edit/reopen check, all number/target checks, structural checker result and coverage |

Use semantic source IDs for exhibits and citations. In Word, retain native OMML equations and editable tables. Use `SEQ` in captions and equation numbers and `REF` to named bookmarks. In LaTeX, use native math, labels, and the venue's citation tooling. Build the bibliography from source metadata under the selected style. After layout changes, update the numbering and links in the target application and verify the saved file. Test one inserted earlier exhibit in an isolated copy when accepting a new profile.

## IEEE PES Transactions journal proof

The [IEEE PES Transactions/OAJPE Word template, Version 1](https://ieee-pes.org/publications/authors-kit/templates-and-sample-of-pes-technical-papers/) was inspected and rendered on 2026-12-05. This profile serves as the internal IEEE Transactions example. Confirm the named IEEE journal and its submission-stage requirements through the [IEEE Template Selector](https://template-selector.ieee.org/) before using the profile for a submission.

| Role | Word proof settings |
|---|---|
| Sheet and measure | US Letter, 48 pt margins, 252 pt (3.5 in) per column and 12 pt gutter. Full-width measure is 516 pt. |
| Title and abstract | Centered Times New Roman 24 pt title. Times New Roman 9 pt bold abstract with italic label, in the first column. |
| Body | Times New Roman 10 pt, justified, 12 pt first-line indent, 1.05 line spacing from the template's Text style (about 12 pt between regular baselines in Word). Use normal tracking and 100% character scale. |
| Headings | Roman-numbered, centered, small caps primary headings. Lettered, left-aligned, italic secondary headings. Both use a 10 pt base size. References use the unnumbered primary style. |
| Figures and tables | `Fig. 1.` below the figure, `TABLE I` above the editable table, and 8 pt captions in the proof. Check the [IEEE graphics guidance](https://journals.ieeeauthorcenter.ieee.org/create-your-ieee-journal-article/create-graphics-for-your-article/resolution-and-size/) at delivery width. |
| Math | Native Word equations with explicit Cambria Math from the template's math settings. This proof uses a 10 pt base size. Italicize Latin quantities and variables, including variable indices. Set function names, text abbreviations, units and descriptive subscripts upright. Follow the venue's symbol rules for Greek letters and vectors. Retain display math so sums can show limits above and below. Set the consecutive `(1)` number in upright Times New Roman at the right column edge. Refer to it as `(1)` in running text and `Equation (1)` at the start of a sentence. |
| References | Cite in first-use order with `[1]`, `[2]`, etc. Render numbered bibliography entries in 8 pt in this proof. |

See Math and Equations in the PES template and Math in Text and Glossary of Typesetting Terms in the [IEEE Editorial Style Manual](https://journals.ieeeauthorcenter.ieee.org/wp-content/uploads/sites/7/IEEE-Editorial-Style-Manual-for-Authors.pdf). Check the saved Word math font and the font actually emitted by the renderer. Published production PDFs can mix a different set of fonts. Record any target-specific Word or LaTeX math settings in that target's own profile.

When author names, index terms, declarations, or other submission elements are unavailable, record the open items with the draft.

## ECG-InterpBench ACM LaTeX proof

Use the [pinned upstream `paper/` project](https://github.com/JayDuan123/2027-kdd-ECG-InterpBench/tree/de4e19d9ee8786eadef9d6530a01d585f933e8fc/paper) when the author selects this example for a two-column research proof. Start from its `acmart` `sigconf,nonacm` configuration, section `\input` layout, `ACM-Reference-Format` bibliography, and `figure*` arrangement for cross-column results. Build from the paper directory with `latexmk -pdf -interaction=nonstopmode -halt-on-error main.tex`. Keep `main.tex`, `sections/`, `generated/`, `references.bib`, and `figures/` together.

Use original paper files together for the reference replay. In the user's manuscript, substitute the project's manuscript text, citations and figure PDFs and point generated macros and tables to its verified analysis. Keep the upstream distinction between audited results and clearly marked draft placeholders. Use native labels and `\ref` for exhibits. Inspect both the first page and the full-width result page in the rebuilt proof. Confirm the current venue class and mode when preparing a submission.
