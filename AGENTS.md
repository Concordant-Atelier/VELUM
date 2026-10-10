# VELUM Repository Instructions

## Project

VELUM — The Veiled Page — Redaction, Proof & Print

VELUM is a lightweight offline Windows desktop application for securely
redacting arbitrary rectangular regions of PDF documents and then printing
or saving the processed result.

Primary development platform:
Windows ARM64 / Snapdragon

Secondary qualification platform:
Windows x64 / HP OMEN

Current proposed stack:
- Python
- PySide6 / Qt
- PyMuPDF
- Git

The stack remains subject to qualification.

## Scope

VELUM is not a general-purpose PDF editor.

Primary goals:
1. Open and view PDFs.
2. Select rectangular redaction regions.
3. Produce genuinely processed/redacted output.
4. Preview the processed output.
5. Print only the processed document.
6. Optionally save a securely redacted PDF.

Avoid unrelated features unless explicitly requested.

## Redaction Safety Invariants

A visible black rectangle is not sufficient redaction.

Never treat cosmetic overlays as secure redaction.

Never print the original PDF with merely visual blackout overlays.

Printing must use the processed output document.

Secure export must remove underlying selected content to the extent supported
and must be verified rather than assumed secure from appearance alone.

Preserve the original source document. Never silently overwrite it.

Do not claim comprehensive redaction security from a test that proves only a
specific property.

## Verification

Distinguish:
- visual correctness;
- content removal;
- saved/exported output correctness;
- print-path correctness;
- residual-data inspection.

Use synthetic documents containing known test secrets when testing redaction.

Tests should attempt to recover known secrets after processing.

Report tests that were not run or could not be run. Never claim unverified
success.

## Development Discipline

Keep changes small and focused.

Do not build a general framework before a working need exists.

Prefer the simplest implementation that satisfies the current milestone.

Do not add cloud services, AI runtime dependencies, accounts, telemetry,
automatic OCR, synchronization, or unrelated PDF editing features unless
explicitly requested.

Do not introduce new external dependencies casually.

Do not publish repositories, create remote resources, use credentials, or
modify files outside this project unless explicitly authorized.

When a task is complete, report:
- files changed;
- behavior implemented;
- verification performed;
- anything not verified;
- remaining known limitations.

## Current Environment

Project root:

C:\CONCORDANT_ATELIER\Projects\VELUM

Current verified development environment:
- Windows ARM64
- Native ARM64 process environment
- Python 3.13 ARM64
- Git installed

Codex command execution is currently affected by a Windows sandbox/helper
failure. Do not interpret command-runner failure as application or repository
failure.

Until that is resolved, do not claim commands or tests were executed unless
actual output was obtained.
