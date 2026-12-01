# Letter Smith reliability update — 2026-11-24

The working source at `C:\Users\oluwa\Documents\Data Vault\TheLetterSmith-main` is now a Git checkout tracking `TheTola/TheLetterSmith`, branch `main`, based on `df05ceebab6e4a436759e8fc960c897a920c1d95`. The pre-change source backup is `TheLetterSmith-before-reliability-20261124.zip` in the parent folder. Existing interface backups and launch scripts were preserved. The changes were subsequently reconciled with `codex/smithletter-integration-2026-11-26` at `825cdf8` on December 1.

## Behavior

- Exact uppercase `TEST` is a transient recipient. Registry creation, settings persistence, canonical project saves, library saves/copies and recovery snapshots are vetoed. Manual Save acknowledges the action without writing a saved project. The title bar identifies a temporary TEST session. Changing to an ordinary recipient resumes saving.
- Recipient setup disables New Project, Save Project and Current Project Curtain. Gray-curtain contrast remains covered by the regression suite.
- Messenger shows title, recipient and URL directly in both attached and detached views. Enter commits the fields and locks populated controls. Double-click unlocks a control. Moving focus does not save. Changed manual links require bounded asynchronous HTTP verification; invalid or unreachable links leave the prior saved URL intact. Publishing replaces a draft URL with the confirmed URL and locks it. Stale URL responses cannot apply newer edits or another project.
- Local-save and online-publication states appear separately. Manually entered links do not claim verified publication. The save-status tooltip explains that later edits require publishing again.
- Publishing reports access checks, upload and public-page verification separately. Failure dialogs retain sign-in/access repair actions and offer Retry publishing for other failures. Retry starts from the current project.
- Recipient-viewer touch controls have at least 44-pixel targets, safe-area offsets and readable text. Startup shows a preparation indicator. Existing mute behavior, image fallbacks and reduced-motion support remain in place.

## Validation

The Windows workflow `.github/workflows/reliability.yml` runs focused persistence, Messenger, save/reopen, project lifecycle, mocked GitHub publication and real QtWebEngine viewer tests using an isolated profile. It does not publish a real letter. Local test logs are retained under `.test-output/` (ignored by Git). Mobile viewport checks cover 320×568, 390×844 and 844×390, including overflow, touch targets and mute state. Native phone testing and a live GitHub deployment are not part of this validation.

### Integration validation — 2026-12-01

All 54 saving and identity checks passed. The phone-layout test passed after adapting its browser identity to the new explicit phone/desktop viewer modes. Updated Python sources parsed successfully, and no merge markers or whitespace errors remained.

Two headless animation checks remain unresolved: `test_classic_page_turn_opens_a_spread_and_can_reverse` and the pixelate case of `test_letter_transition_plays_on_every_page_boundary`. The latter also failed against the untouched upstream template in the same environment; the classic test passed upstream but failed with the reconciled template. Do not treat the complete viewer suite as passing. No live letter was published during validation.
