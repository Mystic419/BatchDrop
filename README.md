# BatchDrop

Organize AI-generated images into batches, review captions and publish general image posts or share them in Civitai model galleries. BatchDrop is a free, independent Windows x64 app by [Mystic419](https://github.com/Mystic419).

[Download BatchDrop 1.0.1](https://github.com/Mystic419/BatchDrop/releases/download/v1.0.1/BatchDrop-Windows-x64-1.0.1.zip) | [Release notes](RELEASE_NOTES.md) | [MIT license](LICENSE) | [Third-party software](THIRD_PARTY.md) | [Support development](https://ko-fi.com/mystic419)

## General image posts

BatchDrop supports PNG, JPEG and WebP images even when your editor omits model information. It generates optional captions from the image itself.

- In **Review**, check **Gallery**. With no model hints, **General Image Post** is selected automatically. A verified checkpoint remains the default when available. You can choose General even with a verified checkpoint or LoRA. Conflicting IDs or failed model lookups require a decision. Check the warning and choose General explicitly only if you want to skip gallery attribution.
- Discovery first checks generation parameters. When they are absent, matching ComfyUI prompt and workflow records can group images saved within 30 seconds of the first image in the same folder. The journal stores fingerprints of these records.
- For files without usable generation records or model hints, **Settings > Timestamp grouping** defaults to five seconds. Only consecutive filenames with the same prefix, trailing underscores, extension and pixel dimensions in one folder qualify. The clock starts at the first file's modification time. Choose **Off** or 1 to 30 seconds. Changes save immediately and apply to future scans. Partial or conflicting records stay separate from timestamp groups.
- BatchDrop puts up to 20 images in one post. Longer runs continue in a new batch with its own review, caption and approval. Drag your cover image to the first position. Hold the thumbnail near either edge of the strip to scroll while dragging. Check **Grouped by timestamp** carefully, especially after copying files. Before approving anything in the review, select a thumbnail after the cover and click **Split here** to move that image and all following images to a new batch. The new batch needs its own caption. **Undo split** restores the group before further edits.
- Saved reviews keep their existing batches. Use **Merge next** to append an adjacent batch without model hints, up to 20 images. This keeps the first batch's text and discards the second caption. **Undo merge** restores both before further edits. Check the combined caption and drag your chosen cover first.
- Add your own text or generate local captions as usual. Confirm **General** in the Publishing destination column. BatchDrop sends the original bytes, including any metadata. Civitai can still identify resources independently.
- The same approval, schedule, limits and duplicate checks apply. General posts are checked against the public post by post and image IDs. Open the post to confirm visibility if processing takes a while. An inconclusive check is never a reason to upload again.

## First run

1. Extract the entire **BatchDrop-Windows-x64-1.0.1.zip** into a writable folder. Double-click **Launch BatchDrop.cmd**. Python, Node.js and the Civitai MCP server are included.
2. In **Discovery**, select a small folder of finished images. For manual titles and descriptions, clear **Generate local captions**. For automatic captions, install the optional runtime and model in **Settings** first.
3. Choose **Save settings**, then **Run discovery now**. Discovery can look up model hashes and version IDs on Civitai. It never uploads images.
4. In **Review**, check each image and its destination. Drag your preferred cover to the first position. Edit the text and approve only the batches you want to post.
5. Open **Publishing**. For a first test, select a single approved batch. **Select ready** includes older approvals across **All reviews** unless you narrow the filter. Check the account, batch count and timing before confirming.

**Publishing sends the original files and their embedded metadata to Civitai.** Check prompts, paths and EXIF data first. Approval alone does not start publishing. Keep the PC awake and BatchDrop running until the session ends.

Choose **How To** or press **F1** on any tab. Use **Dashboard** > **About** for the version and optional support link. Run one copy at a time. Disable startup and scheduled discovery before moving the installation folder.

### Back up before upgrading or deleting originals

The full Windows app stores its journal at **`%LOCALAPPDATA%\BatchDrop\pilot.sqlite3`** outside the extracted folder. It holds reviews, captions, approvals, receipts, schedules and duplicate protection. It cannot recover the original images. The optional saved key stays in Windows Credential Manager.

1. Let the active upload finish. Pause the queue and wait for the session to end. Wait for Discovery to finish and avoid its scheduled start time. Use **Quit BatchDrop** in the tray. Closing the window can leave the app running.
2. Paste `%LOCALAPPDATA%\BatchDrop` into File Explorer. Copy that folder, including any SQLite sidecar files, to a dated private backup outside the installation folder. Keep a separate copy on another drive. Keep paths, captions and account history private.
3. Extract the upgrade into the existing installation. Open BatchDrop and check recent post IDs and approvals before starting a new release. Keep the originals until you have verified each post.

**Restoring an older backup can cause duplicate uploads.** Stop BatchDrop and Discovery first. Preserve the current journal separately. Restore the matching folder as a unit without mixing SQLite files from different dates. Before starting Discovery or publishing, compare recent Civitai posts and drafts with local history, including anything in progress at backup time. An old snapshot may still show a published batch as approved or lack its reservation entirely. Leave uncertain batches out of the selection until reconciled. Prefer the newest intact journal.

## Open the desktop app

For the ZIP, use the included launcher. For a source checkout, double-click **Launch BatchDrop.cmd** in the project folder. It starts the installed Python 3.14 windowed runtime on this PC and falls back to pythonw.exe on PATH if that install is absent. It does not change Windows file associations. BatchDrop.pyw can also be opened with the working Python 3.14 interpreter. A terminal fallback is `python desktop.py`. All three use the same local journal.

- **Dashboard** shows totals across reviews, the latest discovery result, saved reviews and recent activity. Select a review in the list or use the selector in the upper right. Double-click a review to edit it, or a receipt in Recent activity to open its Civitai post. The allowance is a saved snapshot.
- **Discovery** configures the folder and schedule. Run a scan manually or open the compact monitor. New reviews appear in the selector. No review is required to start here.
- **Review** keeps the existing approval workflow. Save or revert pending text before switching. Release schedule controls the selected review.
- **Publishing** opens on **All reviews**. Use the filter on that tab to narrow the queue. It requires explicit selection, confirmation and a session key. Leaving an unconfirmed release clears the key. A running session continues across sections. You can browse other reviews during publishing. Pause and wait for completion before closing BatchDrop.
- **Settings** saves default local release time, group size, interval, cycle size, cooldown and missed-release policy. Defaults apply when a review first gets a schedule. Saved schedules stay intact.

Opening the app does not scan folders, publish pending approvals or change Windows tasks. The source launcher requires the existing Python dependencies.

## Windows system tray

**Settings → Start in tray with Windows** is off by default. Switch it on to launch BatchDrop at sign-in for your Windows account. This setting saves immediately, independently of the X button. If the tray is unavailable, BatchDrop opens visibly. Signing in never starts a publishing session or a scan. Scheduled discovery remains a separate Windows task.

Turn the option off before moving or removing BatchDrop or its Python installation. The app only manages its own matching BatchDrop entry under the current user's Windows Run key. If another installation owns the entry, it is left unchanged. The portable caption test omits this option.

Minimize the desktop or choose **Hide to tray** to keep an authorized session running. Click the BatchDrop icon to restore the same page. Windows may put the icon under the hidden icons arrow. If the tray is unavailable, use normal taskbar minimization.

Right-click for discovery progress, publishing status, the next scheduled time and the last known allowance. **Pause all publishing** lets the current post finish. **Clear pause and review** returns to Publishing, where you must select and confirm a new session. No tray action starts uploads.

**X** exits by default. Turn on **Settings → Minimize to tray when I click X** to keep BatchDrop running instead. This setting saves immediately and persists across restarts. If the tray is unavailable, the enabled option minimizes to the taskbar. **Quit BatchDrop** always requests exit after the usual checks for active publishing and unsaved edits.

While hidden, BatchDrop requests Windows notifications when discovery has results or warnings, a post needs attention or a publishing session ends. Windows notification settings control delivery. Empty scans stay quiet. Independently scheduled discovery runs separately. Keep Windows awake for publishing.

## Optional local captions

When either default file is missing, choose **Set up local captions** on the Dashboard, then **Download model** in Settings. BatchDrop fetches the Q4_K_M model and Q8_0 vision projector from [Huihui Qwen3.5 4B on Hugging Face](https://huggingface.co/mradermacher/Huihui-Qwen3.5-4B-abliterated-GGUF/tree/9d3aebb998fcf084086a3d1c60c31035fcfbf8e1). Both files total 3.07 GB. The app checks file sizes and SHA-256 before installing each file in `local-ai/models`. No Civitai key is needed.

Cancel keeps completed model files. Retry starts the unfinished file again. **Verify files** checks both files offline. A mismatched file stays untouched. Move it aside manually if you want the default version.

For a missing caption runtime on Windows x64, open **Settings** and select **Download CUDA** or **Download CPU**. Progress appears below the model name. Packages come from [llama.cpp b12843](https://github.com/ggml-org/llama.cpp/releases/tag/b12843).

- **NVIDIA CUDA 13.5** downloads about 659 MB. Allow 3 GB of temporary free space. Setup checks for a usable CUDA device before installation.
- **CPU only** downloads about 25 MB. Allow 200 MB of temporary free space. Choose this slower option if your driver or GPU is incompatible.

Setup checks SHA-256 before unpacking, tests the staged server and installs into `local-ai/runtime`. It leaves existing runtime files alone. **Check runtime** starts the local server with `--list-devices` and checks device detection without loading the model. To change builds, close BatchDrop and stop caption jobs, then move the old runtime folder aside and reopen Settings. No PyTorch, LM Studio, system PATH changes or Civitai key are needed for this setup. Running from source still requires Python and the project dependencies.

## Civitai API key

Create a Civitai API key with **Media & Posts** write permission. Keep the key private. Open **Settings** in the desktop app. The status shows whether this Windows user has saved a key. The masked field starts empty. Session keys from older versions were never saved.

- **Test connection** checks the entered key, or the saved key if the field is blank. It reads Civitai posting allowances without uploading anything. A successful read alone does not guarantee posting permissions.
- **Save key** stores one optional generic credential in Windows Credential Manager for this user on this PC. The target is `BatchDrop/civitai.red`. The Windows integration requires pywin32. There is no plaintext fallback.
- If Windows denies credential access (5), you can still enter a one-time key in Publishing. A failed save leaves the masked field ready for a retry.
- To replace it, enter the new key, test it if desired, then click **Replace key** and confirm. Leaving Settings clears unsaved input.
- **Delete saved key** requires a second click to confirm. This removes the local copy. Revoke the key on Civitai to invalidate it. Changes affect future sessions. Pause active publishing and wait for the worker to exit if you want it to stop using the old key.
- In **Publishing**, check **Use saved key** once to remember it across restarts. Uncheck it to use temporary keys. Deleting the saved key resets this preference. Temporary keys are never saved. Every session requires explicit confirmation. CLI publishing still prompts separately.

## Discover new images

Run `python batchdrop.py monitor` or click **Monitor** in Discovery for a compact view of the latest run. **Keep on top** is optional. The progress bar tracks batches processed, including skipped batches. The status and counts distinguish successful captions from missing ones. At completion use **Open review** to inspect results. Older runs show current review coverage because they did not record per-run counts or finish times. Closing the monitor leaves the worker running.

Open **Discovery** from a standard review, or run `python batchdrop.py discovery` without a review. Choose a folder, optional subfolders, days and local time. The initial time is 03:00. Automatic discovery starts disabled. **Generate local captions** is on by default. The local model uses GPU resources when new batches need captions.

1. Choose **Save settings**. Leave scheduling off for a manual test. **Run discovery now** uses the saved settings and launches a separate background process.
2. Each run looks for images absent from prior reviews and upload reservations. The first run includes older files that have never been reviewed. A file with unchanged path, modification time and known size can be skipped without reopening it. Renamed copies are checked by SHA-256. Existing approvals, excluded images and missing originals retain their history.
3. New images go into a separate saved review. Choose the run under **Recent runs**, then **Open review**. Check warnings and any incomplete captions. To retry missing text, run `python batchdrop.py caption NUMBER` with the new review number. No approvals or publishing happen during discovery.
4. For automatic runs, check **Enable scheduled discovery** and save. This registers a per-user Windows scheduled task using the current installation and pythonw.exe. Keep the PC awake and signed in. BatchDrop can be closed. Check **Run missed scan when available** to let Windows run the scan later if your PC was off or asleep at the scheduled time. Uncheck scheduling and save to remove the task. Wait until any active scheduled scan finishes before making changes. If the task belongs to an older BatchDrop folder, saving shows the previous folder and asks before moving the schedule to this copy. Cancel keeps the existing schedule. Unrelated tasks are left alone.

With local captions enabled, discovery also fills missing captions in existing reviews for intact, unreserved batches in the selected folder. Saved captions are preserved. Recent runs shows caption progress. A scan with no new files and no eligible missing captions exits without loading the model or making network requests. New content can trigger anonymous Civitai lookups for hashes or version IDs. No API key is required. `python batchdrop.py discovery --now` runs the same scan in your terminal.

## Validate a saved review

Open PowerShell in the project folder and run `python batchdrop.py validate 1` for review 1. This local Tk window does not need an API key. Select a batch on the left. Click a thumbnail to preview it. The mint border follows your selection. Previews stay in memory.

- **Gallery** defaults to a verified generating checkpoint when available. Pick one verified LoRA from the dropdown to send this batch to that gallery instead. The model name, version and IDs below the selector show the destination. The selection saves immediately. Check the destination before approval. Remove an unstarted approval to change it.
- Drag a thumbnail onto another to move it to that position. The first image is marked **COVER** and goes first in the upload. Clicking alone leaves the order unchanged.
- When Review opens or refreshes, completed batches with all originals missing are hidden. **Show archived** reveals them. Restoring any original to its saved path and refreshing returns the batch to the list. The source folder must be accessible. Both **published** and **verified by me** qualify. Publishing history, dashboard totals, captions, schedules and duplicate protection are preserved.
- **Delete** excludes that image from this review immediately and keeps the original file. Removing the last image removes the unapproved batch and its caption. Discovery still remembers excluded images. **Undo delete** restores the latest removal until the next saved review change or window close.
- Locked batches allow preview only. You can still reorder or remove images in other batches. Existing release slots stay fixed while approvals remain.
- Routine notices clear after three seconds. If you have unsaved text, save it or use **Revert** when prompted in the window before leaving the batch.

1. Open **Release schedule** before the first approval. Preview all active batches, then save the start date and time in local Windows time, image target, release interval, cycle size, pause and missed-release policy. Changing the schedule requires removing pending approvals first. Once a release has started, use a separate review for new work.
2. Compare the image with the title, description and destination. Enter missing text manually or run the caption command separately and refresh. **Save text** keeps a draft. **Approve & next** saves both fields, locks the batch and reserves its exact file hashes. Stale text must be checked again. No bulk approval or automatic approval is performed.
3. **Remove approval** unlocks an unstarted post, keeping saved text. Image, destination and grouping errors block approval. Make grouping corrections before locking the review. Unapproved batches keep their preview positions but are never sent. Prepare a separate review for another folder.
4. Open **Queue** to see all reviews or use `python batchdrop.py queue` to see approvals across reviews. Opening the queue only reads the local journal.

### Desktop publishing queue

Under **Release schedule**, the afternoon preset previews the next 3 PM local release, targeting 100 images every 15 minutes without splitting batches. Save before approving posts. The schedule preview includes all planned posts and counts ready approvals separately. The queue shows actual saved release times, including any previous shifts.

1. Open **Publishing**. Choose **All reviews** or a specific review in the publishing filter. Select rows with Ctrl or Shift, or click **Select ready**. Check the selected titles, destinations and image count. Select ready includes earlier approvals in scope.
2. Choose **Publish now** for the earliest allowed start, **Schedule selected** to enter a future local date and time, or **Use queue times** to keep existing times. The first two replace timing only for the selected approvals after confirmation, starting with the oldest selected review. Whole groups retain their order with the review's interval between selected groups. The scheduler preserves retries, cycle pauses and Civitai allowance checks. Settings defaults alone never start a session.
3. Check the remembered **Use saved key** choice or supply a session key, then confirm the public release. Original files and embedded metadata go to Civitai. Past queue times may run immediately. New approvals cannot join this session. Keep BatchDrop running (the tray is fine) and the computer awake. After exiting, select and confirm again to resume. The displayed allowance is the last recorded snapshot.
4. **Pause all** affects all reviews using this journal. Allow the current post to finish. **Clear pause** enables a new start. Select and confirm again to resume. Closing the queue while its worker runs is blocked.
5. Click the number in the **Post** column beside **Status** to open that post in your browser without changing the selection. You can also select one row and use **Open post**. Select a processing row to see its next gallery check time in the desktop. Processing indicates a receipt. While the desktop is open (including in the tray), BatchDrop checks the public version feed after about two minutes, then backs off from five minutes to six hours. Published means all receipt image IDs matched the post in the selected gallery or general post feed. After 24 hours of inconclusive checks, Check gallery suggests manual inspection while daily checks continue. The public check combines rating categories and follows up to ten pages of 100 results per gallery. Filtering, delays and older posts can still prevent confirmation. Run **Recheck gallery.cmd** to check pending posts immediately without interrupting a release. It uses public metadata only and respects an active gallery cooldown. Never resend solely because a check was inconclusive. Checks use public reads without your key, retain reservations and resume after restart. For uncertainty or interrupted transfers, inspect history and the account before retrying. Selecting a held row shows its reason.

6. If you have checked every image on the post yourself, select that one **processing** or **check gallery** row and click **Mark as verified**. **Verified by me** records your confirmation locally and stops future checks for that post. It does not establish automatic model gallery placement. **Resume checks** restores the previous state and retry schedule. Both actions preserve the original receipt and duplicate protection and send nothing to Civitai.

### Recover from an interrupted image upload

Publishing highlights the first blocking batch and shows guidance for any selected error. Review shows the same advice. A timeout or reported HTTP code can help diagnose the failure. Older records may have no cause.

After **Set aside**, check your Civitai posts and drafts for a match. If neither exists and BatchDrop says **No post requested**, you can upload the batch manually on Civitai. The local record stays reserved. If a post may exist, do not upload again. Inspect any matching draft before deciding whether to finish it or discard it. BatchDrop never deletes remote drafts.

In **Publishing**, select the **uncertain** batch alone. **Set aside** appears only when the stored image reservations are intact and the upload stopped before post creation. This preserves all image hashes and partial upload references, and excludes the batch from future sessions. No files are sent or deleted. Choose **Select ready**, check the remaining batches, then choose and confirm a release option. Account limits, retry times and pauses still apply. Review interrupted images separately and keep the originals.

If all upload references were saved or a post might exist, publishing remains blocked. Check the signed-in account and history before taking further action. Do not restore an old journal to bypass this check.

The single command retains its separate terminal confirmation. Tray operation is available in the desktop only.

### Schedule one batch separately

Use `python batchdrop.py single image1.png image2.png image3.png` with one to 20 explicit file paths in the same folder. BatchDrop checks that all files form one batch, saves a new review in the usual journal, attempts local captioning, and opens validation. Release defaults to roughly three to four minutes after captioning. Change it under Release schedule before approval. Verify the gallery, order, caption and original metadata. Approve and close the window to see the terminal confirmation. Closing without approval stops the session.

The terminal lists only that batch. Confirming and entering your key starts its worker. Past release times may run immediately. Cancelling at the terminal leaves the local approval in the queue. Resume a particular approval using `python batchdrop.py run-queue --only REVIEW BATCH` with the displayed numbers. An unrestricted run-queue includes all eligible approvals. Check history before retrying any interrupted operation.

### Supervised publishing worker

One scoped command-line post and one scheduled desktop post passed live gallery verification. Keep originals in place until you confirm publication. BatchDrop never deletes them.

Only when ready to publish publicly, `python batchdrop.py run-queue` lists pending posts across reviews, requires a typed confirmation and prompts locally for the key. It uploads original files including embedded metadata. It includes only jobs in the confirmed set. Keep the computer awake and the terminal open. The worker uses the project's local official MCP build and checks account allowance for every post and rechecks public version hashes for galleries. It creates posts directly at release time. The earlier live pilot published an existing draft, which is a different API operation.

Use `python batchdrop.py pause` in another terminal to request a stop after the current post. After the worker exits, `python batchdrop.py resume` clears the pause. Start a new supervised session to continue. Closing the process loses no saved approvals. If a write was in flight, inspect history and Civitai before taking further action. Processing means acknowledged by the server, not independently confirmed in the gallery.

The default missed-release policy shifts overdue groups forward when at least one interval late. **available** keeps the original targets and continues in order subject to pacing. **hold** sets late items aside for review. The scheduler defers on exhausted rolling windows, observes read-side Retry-After and retries transient reads up to five attempts. Timeouts and interrupted writes stop the queue with reservations intact. No automatic replay or overnight system wake.

## Prepare a folder for review

Run these from the BatchDrop directory in PowerShell. Replace the sample path with a folder of finished images. Use the same Windows account as the pilot to include its upload reservations.

```powershell
python batchdrop.py prepare .\samples --recursive
python batchdrop.py reviews
python batchdrop.py review 1
```

Each preparation creates a new local snapshot in the local SQLite database. Scanning reads originals without editing or uploading them. The default sends checkpoint hashes, LoRA hashes and explicit LoRA version IDs to public civitai.red endpoints. Verified matches are cached for seven days. Use `--offline` for cache-only operation. Omit `--recursive` to scan one directory. Use `--seconds 60` to change the default 30-second window measured from the first file in each group.

The scanner compares complete MOSS parameter fingerprints within each folder. ComfyUI and timestamp grouping are described above. Review repeated runs, conflicting resources, skipped files and every proposed destination. Identical parameters in rapid consecutive runs can merge. A short hash is a candidate match. No review constitutes approval. Duplicate checks use exact file bytes in the active review and current local upload history, including uncertain writes. Earlier manual Civitai uploads outside this database cannot be detected.

Gallery choices are built during preparation. A LoRA needs a shared verified reference across all batch members. Supported references include generation settings with Lora hashes (10, 12 or 64 hexadecimal characters), typed JSON LoRA version IDs, and typed LoRA entries in Civitai resources. File names alone cannot identify a gallery. General posts do not require a verified LoRA. Older snapshots retain their original lookup results. Prepare a new review to scan for additional references. This does not carry over captions or approvals.

Use the displayed review number in place of 1. Image numbers follow # and the representative has a star. Each command below is an independent example. Corrections save immediately in the selected snapshot. Exclusion leaves files and reservations intact. Rescanning creates a fresh review without previous edits.

| Command | Effect |
|---|---|
| `python batchdrop.py review 1 --cover 3` | Move image 3 to the front as cover |
| `python batchdrop.py review 1 --split 2` | Start another batch at image 2 |
| `python batchdrop.py review 1 --merge 2 1` | Append batch 2 to batch 1 |
| `python batchdrop.py review 1 --move 4 1` | Append image 4 to batch 1 |
| `python batchdrop.py review 1 --exclude 4` | Exclude image 4 |
| `python batchdrop.py review 1 --exclude-batch 2` | Exclude batch 2 |

## Generate local titles and descriptions

### Optional two-step preview

Run `python batchdrop.py caption 1 --repair 11 15 --two-step --preview` to try alternative captions for previously generated batches 11 through 15 without saving. For new batches, use `python batchdrop.py caption 1 --limit 5 --two-step --preview`. Preview candidates are transient. Another run may produce different text.

One local model extracts visual clues from each representative, then a text-only request creates the title and short description. The notes stay in memory. If the final output needs another attempt, only the text step repeats. Invalid visual notes can trigger one more image request. Edit description_instructions.txt and title_instructions.txt or pass `--instructions` for the visual step and `--title-instructions` for the writing step. Omitting `--two-step` keeps the original single-pass workflow. Omitting `--preview` saves successful results.

Default descriptions have a 20-word limit and a single-sentence check. Use `--max-words 15` to adjust the limit or `--max-words 0` to disable word counting. Custom instruction files have no automatic sentence or length limits unless a word count is specified. BatchDrop retries once for invalid output, six consecutive words copied from instructions, exact repeated descriptions of eight or more words, length violations or similar titles. With the default instructions, a generic person-led title or a title over five words also triggers the same bounded retry. Title warnings identify other matching batches at generation time and never compare against the same batch. A similar title may still be saved with a note. If both attempts fail validation or the image cannot be read, the worker tries another member of the same batch in upload order. It stops at the first valid caption and identifies the fallback image in the review notes. The cover and upload order stay unchanged. If all images fail, existing text stays intact. Changed or missing originals still block approval.

Use **Title ideas** beside the title in an unlocked review to request up to three alternatives based on the current description. The local model reads the description alone. The menu filters repeats and can return fewer than three options. Choose a title or keep the current one. Changes remain editable until Save text or Approve & next. Switching batches or editing text during generation discards the stale suggestions.

Run `python batchdrop.py caption 1 --repair 11 15` to replace generated captions on active batches 11 through 15 only. The range is inclusive. Manual edits and batches without captions are skipped. Valid replacements save immediately. Review the output for factual errors before publishing.

Use the existing review number. A new preparation creates a different snapshot. Try three batches first, then continue the same review if the style works.

```powershell
python batchdrop.py caption 1 --limit 3
python batchdrop.py caption 1
```

The second command fills missing captions only. Each result saves immediately. Ctrl+C stops the worker and a later run resumes missing work. Only active batches are included, even if their attribution still needs review. Captioning never approves, uploads or publishes. The selected cover is checked against the saved file hash, resized in memory to fit 896 pixels per side and stripped of metadata for local inference. No image copies are written. Confirm generated details by eye.

| Command | Effect |
|---|---|
| `python batchdrop.py review 1` | Show saved text, review flags and representatives |
| `python batchdrop.py caption 1 --batch 2` | Generate missing text for batch 2 |
| `python batchdrop.py caption 1 --batch 2 --regenerate` | Replace batch 2's text, including manual edits, only after valid generation |
| `python batchdrop.py edit-caption 1 2 --title "Harbor Light"` | Edit one existing title without starting Qwen |
| `python batchdrop.py edit-caption 1 2 --title "Harbor Light" --description "A sailboat crosses the bay."` | Set both fields manually |

Changing a cover or group marks retained captions for review. Inspect them and edit or regenerate explicitly. Removing a batch also removes its caption. A merge keeps the destination caption for review. The current CLI has no undo.

Edit caption_instructions.txt or pass `--instructions path.txt` (UTF-8, up to 3000 characters). Changes affect future generation only. For the local Windows setup, the default model is Huihui Qwen3.5 4B Q4_K_M with the Q8_0 projector under local-ai/models. Use `--model` and `--projector` together to try another compatible GGUF pair. The default executable is local-ai/runtime/llama-server.exe. Only override `--server` with a trusted compatible executable. One offline worker runs on Windows loopback per caption session and exits at the end. No Civitai key is needed.

## Try it offline

Run `python batchdrop.py scan samples` to suggest groups in one folder without IDs or credentials. The scanner compares identical MOSS parameters within 30 seconds of the first file's modification time. This standalone scan uses the default five-second timestamp fallback and supports matching ComfyUI records. Duplicate flags refer to identical file bytes within this scan. Review every suggestion, especially repeated runs. A checkpoint hash is a hint only.

Open PowerShell in the source folder. The command line requires Python and Pillow. The test suite also needs the Python MCP SDK and Node 20+. Tested locally with Python 3.14 and Node 24. Use a dedicated environment if installing dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest -v
```

Replace the example paths and IDs with a matching pair from your intended model page. File order is post order.

```powershell
$batch = @('--model','897413','--version','3461841','--title','Example','--description','Test batch','D:\images\one.png','D:\images\two.png')
.\.venv\Scripts\python.exe batchdrop.py preview @batch
```

Preview never contacts Civitai. It reports paths, dimensions, hashes, metadata keys and selected JSON hints. Confirm the version yourself. Resource hints can include LoRAs or secondary models. BatchDrop accepts 1–20 still PNG, JPEG or WebP files up to 10 MiB and 40 MP each. Image data and metadata stay intact, including any private prompts, workflow paths and EXIF information.

## Supervised validation only

With approval, run `python batchdrop.py limits` for one authenticated read of posting allowances. Enter the key at the hidden prompt only. This command needs no images, opens no queue database and makes no uploads.

Run `python batchdrop.py target 897413 3461841 6521ad07be` for the Big Love sample check. Only the version ID goes to the public .red API. The model ID and short hash are compared locally. A match does not prove gallery placement.

- Replacing preview with check performs a public model lookup and one authenticated limits read. Enter the key only at the hidden local prompt. No saved credentials. A failed public lookup blocks writes.
- Draft and publish are separate real write commands. Each requires --server pointing to a trusted, independently built [official Civitai MCP server](https://github.com/civitai/civitai-mcp-server) dist/index.js and an exact interactive confirmation. Follow the upstream pnpm install and pnpm build steps in a separate checkout. Do not run an untrusted build. The child receives the key via its environment. The source checkout excludes the server. The full Windows package includes its own bundled server.
- The draft command uploads privately. The publish command creates a new public post immediately. Never run publish on a batch already submitted as a draft. After separate publication approval, use `python batchdrop.py publish-draft POST_ID` on the same PC and Windows account that created the draft. Confirm it is still unpublished first. This uses the saved draft receipt and local official server, checks allowance before and after publication, and checks the public gallery. Never retry an uncertain publication. Afterward, verify can use the original draft receipt to check the public gallery without changing local state or uploading again.
- Run python batchdrop.py history for local receipts. Run python batchdrop.py verify POST_ID for a public version feed check after processing. Check the website separately.
- Keep %LOCALAPPDATA%\BatchDrop\pilot.sqlite3 private. It contains paths, descriptions, hashes and remote IDs. Any reserved hash blocks another submission across restarts. If interrupted, check Civitai and history before proceeding. No automatic retries or unlocks.



## Building from source

### Developer build and local verification

Use a clean build environment with standard Windows x64 CPython 3.14.2 including Tk. Install the pins in `requirements.txt` and `portable-requirements.txt`. Use Node.js 24.13.0 Windows x64 and a trusted checkout of [Civitai MCP](https://github.com/civitai/civitai-mcp-server/tree/2f2bd7472e83ee20e37687a9c51039034d44fb61) under `civitai-mcp-server`. Reproduce the hoisted dependencies with pnpm 10.28.1 using `pnpm install --frozen-lockfile --node-linker=hoisted` and run `pnpm build` in that checkout. The build verifies the pinned Node, esbuild 0.28.0 and server bundle checksums. Recheck pinned versions and third-party licenses before public release.

Run `python build_portable.py --full` then `python check_portable.py`. The latter executes the trusted ZIP in a temporary directory with an isolated search path and a loopback HTTP mock. It supplies only synthetic image data. The schedule test then uses the bundled interpreter, two synthetic approvals and a mock publisher. It waits for the next local minute, verifies only the selected image was sent, and starts a second process to check that the other approval stays idle. The default test mocks the Windows notification icon. Run `python check_portable.py --native-tray` in a fresh interactive Windows profile with a working notification area for the native tray check. Both modes use a disposable app profile. No real account is required.

## Portable caption test for Windows x64

Run `python build_portable.py` from a standard Windows x64 CPython 3.14 installation with Tk and the pinned Pillow version. The ZIP in `dist` contains an isolated interpreter and a caption-only desktop build. Extract everything to a writable directory and open **Launch BatchDrop.cmd**. In Settings get the CPU runtime and download the model. Then run **Test offline caption.cmd** to generate one caption from synthetic shapes. No image files or account are required.

This test build omits the publishing dependencies and hides API key controls. Its separate journal is under `%LOCALAPPDATA%\BatchDropTest`. Use manual discovery only during portable testing so the Windows schedule stays unchanged.
