# BatchDrop 1.0.0 for Windows x64

BatchDrop turns a folder of generated images into organized Civitai posts. Review each batch, choose its cover and gallery, then publish selected approvals now or on a schedule.

## Getting started

1. Download **BatchDrop-Windows-x64-1.0.0.zip** and extract the whole folder to a writable location. Double-click **Launch BatchDrop.cmd**. Python and Node.js are included.
2. Open **Discovery** and choose a small folder for your first scan. Clear **Generate local captions** to write your own text, or install the optional model and runtime in **Settings**. Save settings and choose **Run discovery now**.
3. Open **Review**. Check every image, drag the cover to the first position, and confirm the caption and gallery. Approval alone never starts an upload.
4. In **Publishing**, choose one review or **All reviews**. Check the selected rows and account before confirming. **Select ready** includes older approvals in the current filter. Keep the PC awake and BatchDrop running for scheduled publishing.

Press **F1** for help on any tab. Scheduled discovery can run while BatchDrop is closed and you are signed in. It never publishes.

## Before publishing

- Discovery can send model hashes or version IDs to Civitai. Captions are generated locally. Publishing sends original files with embedded metadata, which may include prompts, paths and location data.
- Use a Civitai key with Media & Posts write permission. Saving the key in Windows Credential Manager is optional.
- Posting limits and gallery delays apply. If a submission is uncertain, check your posts and drafts before trying again. Keep originals until you verify the post.

## Upgrading from a preview

Wait for active work to finish, quit from the tray and back up the entire %LOCALAPPDATA%\BatchDrop folder. Extract the update over your existing installation. Settings, approvals and receipts use the existing journal. Check your queue before confirming a new session.

[User guide](https://github.com/Mystic419/BatchDrop#readme) · [Report a problem](https://github.com/Mystic419/BatchDrop/issues) · [Support development](https://ko-fi.com/mystic419)
