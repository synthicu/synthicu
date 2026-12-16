# Reading the synthetic ICU record

Synthetic data. Clinically unreviewed.

## The patients are made, not real

The suite creates fictional adult ICU stays. It does not copy a real patient's
chart. No language model writes the data or notes: rules and
deterministic templates produce them. The records support research on how agents
read charts. They are not advice for treating a patient.

## How a stay unfolds

A set of rules generates a course of illness, organ support, measurements and
care entries. Starting scenarios include septic shock, acute respiratory distress
syndrome, diabetic ketoacidosis, isolated acute kidney injury and elective
surgery. This is a limited set of situations, not the full range of ICU practice.

The course is generated in advance. An agent can read the record but cannot
change the patient's course by choosing treatment. Delays, missing observations,
artefacts and amended results are deliberately included. Unintended errors may
also be present.

## What the chart shows

The chart brings together observations, laboratory results, medication entries,
fluid records, procedures, notes and reports. A note or report is text, not a
diagnostic image. Entries have two times: when something happened and when its
documentation became available. Moving the chart clock shows what a reader could
have known then, including corrections only after they were recorded.

A missing value does not automatically mean normal, negative or not done.
Computer-calculated benchmark answers are kept separate from the chart an agent
reads.

## Reading the patient chart

This guide describes documented behaviour, not verification of your supplied version.

**Layout and columns.** Use the patient summary for context and chart navigation
for observations, results, fluids, documents and the Medication chart. Time grid
groups observations by organ system or shows all medicines. Choose the column
width and open cell details for every value and its source. Compact cells can
show only the latest event. Times are UTC. Results-grid columns run newest first;
intake/output columns run oldest first. A shared time column does not establish
a shared specimen or panel.

**As of.** The cutoff controls which information is available, including amended
results and late notes. Event time places the occurrence; availability time
reveals its record. Moving a display window does not move that information clock.
Ordinary source review can expose the full record; it is not a blinded replay
boundary. Fixed mode enforces a ceiling.

**Medication administration record (MAR).** Read recorded givings and infusion
rates with their route, units and times. The Medication chart distinguishes
prescriptions, givings, holds and stops. Due-dose diamonds and missed-dose squares
represent explicit records where supported; open details for reasons and source
links. A blank cell does not establish an omission. An unknown infusion end does
not prove treatment continued. These entries provide no dosing advice.

**Notes, procedures, lines and drains.** Read notes as recorded text, with their
available versions. Reports contain no diagnostic images. Procedure intervals
record entries such as lines and airways, not a complete device inventory. An
interval ending does not prove physical removal. A drain entry alone does not
establish site, patency or output. A recorded side shows after the procedure name for chest drains and pleural taps.
A missing side stays unknown. This describes the intended behaviour, not validation of a
particular build.

**Simplifications.** Read fluid totals as partial documented amounts. Authored
notes and orders do not change physiology, give medicines or create results.

## How realism is checked

Automated rules look for internal inconsistencies, including time order and
relationships between measurements, support and chart entries. Surveys summarise
generated patterns and compare them with stated clinical targets. A clinician's
decisions guide targets and resolve disputed modelling choices.

These steps check different things. A rule passing does not prove clinical
realism; matching a target does not validate every stay. Earlier reports describe
their own versions. A completed blinded clinician realism study is not established
by this explainer.

## One simple diagram

Five boxes run left to right: “Fictional stay rules”, “Measurements and care”,
“Chart entries with two times”, “Chart at the chosen time” and “Reader assessment”.
Below them, arrows from “Consistency checks”, “Pattern surveys” and “Clinical
decisions” point back to the record-building stages.

Sources: [public README](PUBLIC_README_v1.md),
[datasheet](DATASHEET.md),
[known limitations](KNOWN_LIMITATIONS.md),
[dictionary](../DICTIONARY.md) and
[clinical glossary](GLOSSARY.md).
