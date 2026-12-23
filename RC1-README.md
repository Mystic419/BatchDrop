# BatchDrop 1.0.0 RC1 source update

Apply these files to a clean copy of Mystic419/BatchDrop at 32dfa7a0eaa6b9a8d4c58a43d24d8b1d2f90509a. This is an overlay. Keep existing work separate.
Run `python -B -m unittest -v test_multi_review` from the source root. The ten tests use isolated SQLite journals and mock network submissions. The Windows package reuses Preview 14 binaries. No database schema change.

## Windows checks before release

1. Back up the journal with BatchDrop closed. Keep the original images available. Verify existing Windows discovery and startup paths after switching installations.
2. Check How To and F1 on every tab at normal and enlarged display scaling. Verify that confirmation buttons and the gray temporary key field fit.
3. Check All reviews and an individual review. Verify counts, receipts, held rows and the oldest approved review. Inspect each confirmation mode and cancel without posting.
4. During the next owner-approved release, check review navigation, progress, pause and completion. Verify each receipt against the intended account. Later approvals must stay out of that release.
