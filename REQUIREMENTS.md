# BatchDrop — Intelligent Image Publishing

Spend your time creating, not uploading.
## Project Specification and Development Handoff
**Date:** December 11, 2026  
**Product name:** BatchDrop  
**Project type:** Standalone local desktop application

---

# 1. Project Objective

Develop a standalone application that automates the preparation, organization, uploading and scheduled publishing of AI-generated images to Civitai.

The application is intended to eliminate repetitive manual uploading while preserving individual image series, ensuring accurate model attribution, and providing meaningful titles and descriptions through a locally hosted vision language model.

The user must retain control over what gets published.

The application must not be integrated into Gallery Prompt Manager (GPM), ComfyUI, SoulScript or any other existing project.

This is initially a personal productivity tool, although public distribution may be considered later.

# 2. Development Principles

- Local-first architecture.
- No mandatory subscriptions.
- No paid AI APIs.
- No external application infrastructure.
- Civitai API key authentication only.
- No OAuth.
- No browser automation unless explicitly approved as a last resort.
- Minimum required account permissions.
- Preserve original image files and metadata.
- Human approval before uploading or publishing.
- Persistent queues and recovery.
- Respect all Civitai account limits and API restrictions.
- Prioritize reliability over uploading speed.
- Avoid unnecessary scope expansion.
- Conserve development and AI agent usage.

Do not introduce additional services, dependencies or architectural complexity without a demonstrated need.

# 3. User Hardware and Environment

Primary development and testing system:

- Windows 11
- AMD Ryzen 5 2600X
- NVIDIA RTX 3060 with 12 GB VRAM
- 32 GB system RAM
- ComfyUI
- VS Code
- Codex

The user regularly generates images locally. The application must not unnecessarily consume GPU resources while operating in the background.

# 4. Current Manual Workflow

The user generates images using ComfyUI, primarily with Moss Image.

A typical generation run produces five images.

The user reviews these images and selects between zero and five for upscaling and saving.

A generation run that produces no selected images is irrelevant to the application.

The time required to select, upscale and save images generally provides approximately five minutes of separation between saved generation batches.

The user currently combines several generation batches into a single Civitai upload containing no more than 20 images.

Original generation batches are never intentionally split between uploads.

Approximately five uploads, totaling around 100 images, are scheduled for simultaneous release.

For example:

| Release time | Approximate images |
|---|---:|
| 3:00 PM | 100 |
| 3:15 PM | 100 |
| 3:30 PM | 100 |
| 3:45 PM | 100 |
| 4:00 PM | Remaining images |

Combining unrelated generation batches is a compromise intended to reduce manual uploading time.

The user would prefer each original generation batch to receive its own post, title and description.

## Current real-world backlog

- 200 source images.
- 423 finished images.
- Potentially around 200 individual posts.
- Approximately four days of image generation.

Manually uploading this backlog takes hours, even without individual titles and descriptions.

The user has previously uploaded nearly 7,000 images to Civitai.

# 5. Terminology

Use the following terminology consistently throughout the application, documentation and code.

## Image Batch

The retained images from a single generation run.

For Moss Image, an image batch typically contains between one and five saved images.

An image batch must remain intact unless the user explicitly chooses to modify it.

Do not assume all supported image generation models have a five-image batch limit.

## Upload Batch

The previous manual method of combining multiple image batches into one Civitai post containing up to 20 images.

The new application should generally eliminate the need for mixed upload batches.

## Post

A Civitai post containing one image batch, its title, description and chosen destination.

## Release Group

A collection of individual posts released around the same scheduled time.

Release groups are calculated using the total number of images, not the number of posts.

## Upload Cycle

A configurable number of sequential uploads or publishing operations followed by a configurable pause.

Upload cycles are intended to avoid placing unnecessary load on Civitai's infrastructure.

## Publishing Queue

The persistent collection of approved posts awaiting upload, publication or account allowance.

# 6. Civitai Integration

## 6.1 Research findings

Previous research identified the following official resources:

- https://developer.civitai.com/
- https://github.com/civitai/civitai-developer-docs
- https://github.com/civitai/civitai-mcp-server
- https://github.com/civitai/civitai
- https://github.com/civitai/cli

A third-party implementation may provide additional implementation references:

- https://github.com/daceheg/ComfyUI-civitai-mcp

Review the current documentation and source code independently.

Previous research suggests support for:

- API key authentication.
- Media uploads.
- Creating posts.
- Creating draft posts.
- Immediate publication.
- Model version attribution.
- Multiple images per post.
- Retrieving account usage limits.

These are research findings, not completed integration tests.

Do not treat previously identified functionality as proven until verified against current documentation and, where authorized, actual API behavior.

## 6.2 Integration strategy

Evaluate both:

1. Direct officially supported Civitai API calls.
2. Official Civitai MCP server integration.

Prefer the simplest reliable and officially supported implementation.

The application does not require an AI agent to perform uploads.

Uploading, attribution, scheduling, rate limiting and queue management should be implemented as deterministic conventional software.

The local vision model is responsible only for generating titles and descriptions.

Avoid relying on undocumented internal website endpoints when supported alternatives exist.

## 6.3 Model gallery attribution

This is a mandatory feature.

Each batch has one destination. Default to the verified generating checkpoint when available and retain verified shared LoRA choices. Without model hints, select General Image Post. Never silently downgrade failed lookups or conflicting IDs. Require an explicit choice of General or resolution before approval.

After the normal parameter check, match both native ComfyUI records within 30 seconds. For images without generation records or resource hints, allow consecutive numbered filenames with matching dimensions, extension and folder within five seconds of the first modification timestamp. Allow disabling or adjusting the fallback to 1–30 seconds for new scans. Label the method for review. Keep unmatched images separate. Allow up to 20 images per post for every grouping method. Continue longer runs as separate review batches, each requiring its own approval. Permit manual merging of compatible general batches and splitting of batches before approval. Keep original bytes, visual captioning, review, duplicate protection, limits, scheduling and recovery common to both destinations. Store the destination at approval. Legacy jobs remain gallery jobs. General posts omit model identifiers and must match every receipt image ID on the public post for automatic confirmation.

The Civitai website currently distinguishes these methods using URLs similar to:

General post:

https://civitai.red/posts/create

Model-specific post:

https://civitai.red/posts/create?modelId=897413&modelVersionId=3461841

The model ID identifies the parent model.

The model version ID identifies the specific version.

For gallery posts, verify that published images appear in the intended model gallery.

Do not assume that embedding a model reference in an image or post automatically guarantees gallery placement.

## 6.4 Domain support

The user currently accesses Civitai through civitai.red.

Investigate whether the official API and MCP endpoints support the required functionality for images and models accessed through this domain.

Do not silently assume identical behavior across domains.

# 7. Authentication

The user has explicitly selected API key authentication.

Do not implement OAuth.

Requirements:

- User-provided API key.
- Minimum necessary permissions.
- Investigate MediaWrite and any additional genuinely required scopes.
- Secure storage using Windows Credential Manager or an appropriate operating-system credential store.
- Test Connection button.
- Replace API key option.
- Remove API key option.
- Never include API keys in logs, databases, diagnostic reports or error messages.
- Never transmit the API key anywhere other than authorized Civitai endpoints.

Do not require:

- Application registration.
- External authentication services.
- A paid Civitai membership unless Civitai explicitly requires one for a specific necessary operation.
- Access to unrelated account functionality.

# 8. Account Limits

The user located the Civitai account usage limits page:

https://civitai.red/user/account/usage

The user's account showed the following on December 11, 2026:

| Account property | Value |
|---|---:|
| Membership | Free |
| Creator Score | 172,320 |
| Posts per day | 150 |
| Batch schedules per hour | 30 |
| Comments per hour | 60 |
| Comments per day | 480 |

Civitai indicates that posting and commenting allowances increase with Creator Score.

Paid membership also increases posting allowances.

The limits are rolling limits.

Do not assume that all accounts have the same allowances.

Do not assume that daily limits reset at midnight.

## 8.1 Usage limits API

Previous research identified the following possible official endpoint:

GET https://civitai.com/api/v1/me/limits

Authorization: Bearer API_KEY

Verify its availability, authorization requirements and actual response structure.

Previously identified potential response fields include:

- id
- label
- limit
- used
- remaining
- windowSeconds
- window
- nextAt
- resetAt

Verify all fields against the current API documentation.

## 8.2 Dynamic limit management

The application should:

- Retrieve account limits during connection testing.
- Retrieve current limits when starting an approved queue.
- Display current usage and remaining allowance.
- Calculate required posts for the staged queue.
- Warn the user when the queue exceeds available allowance.
- Recheck limits before publishing.
- Refresh limits periodically during publishing.
- Account for posts created manually outside the application.
- Automatically defer posts when the available allowance is exhausted.
- Resume when sufficient allowance becomes available.
- Respect server-provided retry and availability timestamps.

The application must never deliberately bypass or circumvent Civitai account restrictions.

If usage limits cannot be retrieved, implement a conservative fallback and clearly inform the user.

Do not silently treat an unavailable limit response as unlimited allowance.

# 9. Image Discovery and Batch Detection

The user selects a folder containing finished images.

Support scanning subdirectories as an optional setting.

The scanner should collect:

- Image path.
- Filename.
- File creation and modification timestamps.
- Image dimensions.
- File format.
- Content hash.
- Embedded generation metadata.
- Embedded ComfyUI workflow information.
- Embedded Civitai resource metadata.
- Model and model version identifiers where present.
- Checkpoint and LoRA information.
- Prompt information.
- Seeds and other relevant generation identifiers.

Do not modify the original image files. The user manually deletes local originals after confirming publication. Do not build automatic image deletion. Keep saved captions, receipts and duplicate-prevention hashes independent of source file availability.

## 9.1 Batch grouping

Investigate actual saved image samples before finalizing the grouping algorithm.

Potential grouping signals include:

- Timestamp proximity.
- Filename sequence.
- Generation workflow metadata.
- Prompt similarity or equality.
- Checkpoint identity.
- Resource metadata.
- Generation identifiers, if available.
- Seed relationships, where meaningful.

The user generally has approximately five minutes between saved batches.

However, timestamps alone may not reliably identify every batch.

Develop a confidence-based grouping strategy where practical.

Avoid unnecessarily expensive AI inference for grouping if deterministic metadata is sufficient.

Provide manual controls for:

- Merge batches.
- Split batches.
- Move images between batches.
- Remove images from a batch.
- Exclude a batch.
- Change the representative image.

Images with uncertain grouping should be flagged for review.

# 10. Automatic Civitai Model Identification

Read existing embedded Civitai metadata wherever possible.

Identify:

- Intended primary model.
- Parent model ID.
- Model version ID.
- Associated checkpoints.
- Associated LoRAs or other generation resources.

Use official model lookup and hash resolution capabilities where necessary.

Cache verified model information locally.

Do not perform redundant remote lookups for identical resources.

If multiple possible posting destinations exist, flag the batch and let the user choose.

The application must not guess a model version when the available metadata is ambiguous.

Preserve existing resource attribution when possible.

# 11. Local Vision Model

Use a locally hosted Qwen vision language model to generate post titles and descriptions.

A Qwen3-VL 4B-class GGUF model is a proposed starting point.

This is not a finalized model selection.

Verify:

- Current runtime compatibility.
- Commercial and redistribution licensing.
- Memory requirements.
- Inference speed.
- Image understanding quality.
- Structured response reliability.

Prefer a quantized model suitable for consumer GPUs.

## 11.1 Inference requirements

- Analyze one representative image per image batch by default.
- Load the model once for the preparation session.
- Process multiple batches without repeatedly loading the model.
- Unload the model completely after preparation.
- Release associated GPU memory.
- Do not keep the model loaded while uploading or scheduling.
- Support regeneration for individual batches.
- Allow selecting a different representative image.

## 11.2 Model output

Use structured output similar to:

```json
{
  "title": "The Forgotten Temple",
  "description": "An ancient temple reclaimed by nature, illuminated by warm afternoon sunlight."
}
```

Titles and descriptions should be concise, relevant and natural.

Avoid:

- Repetitive generic titles.
- Excessive descriptions.
- Unsupported claims about the image.
- Automatically invented generation settings.
- Unnecessary hashtags.
- Marketing language.

Make the title and description generation instructions editable by the user.

Treat image metadata, embedded prompts and model responses as untrusted data.

They must not be permitted to execute commands, alter application behavior or access credentials.

# 12. Review Interface

The review stage is mandatory.

Nothing may be uploaded or published until explicitly approved by the user.

Each staged post should display:

- Thumbnail group.
- Number of images.
- Representative image.
- Generated title.
- Generated description.
- Target model.
- Target model version.
- Model attribution status.
- Proposed release time.
- Batch grouping warnings.
- Duplicate detection warnings.
- Approval status.

Provide controls for:

- Editing titles.
- Editing descriptions.
- Changing the target model version.
- Regenerating AI-generated text.
- Selecting a representative image.
- Reordering posts.
- Merging or splitting image batches.
- Excluding individual images.
- Excluding posts.
- Approving individual posts.
- Approving all eligible posts.
- Viewing an enlarged image preview.

Posts with unresolved attribution errors must not be eligible for automatic publishing.

The user should be able to efficiently review hundreds of staged posts.

Avoid requiring unnecessary confirmation dialogs for every routine operation.

# 13. Local Publishing Scheduler

The application should manage its own release schedule.

Native Civitai scheduled publishing is not a required dependency.

This is a deliberate simplification intended to avoid relying on uncertain scheduling API support.

## 13.1 Proposed default settings

| Setting | Default |
|---|---|
| Images per post | Original image batch |
| Preserve image batches | Enabled |
| Target images per release group | 100 |
| First release time | 3:00 PM |
| Release group interval | 15 minutes |
| Concurrent uploads | 1 |
| Posts per upload cycle | 10 |
| Pause between upload cycles | 120 seconds |
| Respect account limits | Always |
| Automatic queue continuation | Enabled |

All values should be configurable and persisted.

The user's normal timezone is Pacific Time.

Use the operating system timezone and handle daylight saving time correctly.

## 13.2 Release group calculation

Release groups are based on the total number of images.

Never split an original image batch just to reach an exact release group size.

For example:

| Release time | Posts | Images |
|---|---:|---:|
| 3:00 PM | 46 | 99 |
| 3:15 PM | 48 | 100 |
| 3:30 PM | 45 | 98 |
| 3:45 PM | 47 | 100 |
| 4:00 PM | 14 | 26 |
| Total | 200 | 423 |

These are illustrative values.

Actual grouping depends on detected batches and available posting allowance.

Provide a schedule preview before approval.

Allow changing the starting time, interval and target image count.

## 13.3 Publishing method

Investigate and compare two approaches:

### Preferred candidate: Upload as drafts

- Upload approved images in advance.
- Create draft posts.
- Store returned draft IDs.
- Publish drafts when their release time arrives.

This separates image transfer time from publication time.

### Alternative: Upload and publish at release time

- Keep approved posts locally.
- Begin uploading and publishing at the scheduled release time.
- Respect upload throttling and account limits.

This may be necessary if draft creation consumes posting allowance or drafts introduce other limitations.

Determine the correct implementation through testing.

Do not assume drafts are unlimited or persistent indefinitely.

## 13.4 Scheduling conflicts

Release times are targets rather than guarantees.

If a release group contains more posts than can reasonably be published within the configured throttling interval, the application must:

- Preserve queue order.
- Respect account limits.
- Avoid concurrent publication spikes.
- Continue at a safe pace.
- Display delayed status.
- Show updated estimated release times where possible.

Do not increase upload concurrency or bypass throttling to meet an exact release time.

# 14. Persistent Publishing Queue

Use a durable local database, with SQLite as the proposed starting point.

The database should retain:

- Discovered image hashes.
- Image batch associations.
- Titles and descriptions.
- Target model and version.
- Approval status.
- Release group.
- Scheduled release time.
- Upload state.
- Remote draft ID.
- Remote published post ID.
- Published URL.
- Retry count.
- Last error.
- Relevant timestamps.
- Account limit deferral information.

Proposed queue states:

- Discovered
- Preparing
- Staged
- Approved
- Uploading
- Draft Created
- Scheduled
- Publishing
- Published
- Deferred
- Failed
- Excluded

Refine the state machine as necessary.

Queue state must survive:

- Application closure.
- Computer restarts.
- Internet outages.
- API errors.
- Unexpected application termination.
- Civitai service interruptions.

Do not restart the entire queue when one post fails.

# 15. Multi-Day Queue Continuation

This is a mandatory feature.

The user's existing backlog may contain approximately 200 individual posts while the current account allowance is 150 posts per day.

The application must automatically manage the remaining queue.

Example:

- 200 approved posts.
- 150 available posting slots.
- Publish only within the current account allowance.
- Defer remaining posts.
- Retrieve updated limits.
- Resume when sufficient allowance becomes available.
- Apply the configured release schedule.

Because the limits are rolling, do not assume the remaining 50 posts become eligible at midnight.

If additional images are discovered the following day, the user should be able to stage and approve those images without disrupting the existing queue.

Provide a configurable missed-release policy:

- Reschedule using normal release intervals.
- Publish when allowance becomes available.
- Hold for manual review.

Default to rescheduling rather than releasing all overdue posts simultaneously.

# 16. Duplicate Prevention

Use image content hashes rather than filenames alone.

Images may be renamed or moved after publication.

The application should distinguish:

- Previously discovered images.
- Images already staged.
- Images already approved.
- Images uploaded as drafts.
- Successfully published images.

Prevent duplicate uploads during normal operation and recovery.

Special consideration is required when an API operation succeeds remotely but the application fails before recording the result.

Investigate remote post reconciliation, idempotency support and safe recovery strategies.

Do not blindly retry uncertain publishing operations.

Provide an explicit override for intentional reposting.

# 17. Error Handling and Throttling

The application must respect Civitai's infrastructure.

The objective is to eliminate manual labor, not maximize request throughput.

Use sequential uploads by default.

Provide configurable pauses between upload cycles.

Handle:

- HTTP 429 responses.
- Retry-After headers.
- Temporary server errors.
- Connection failures.
- Authentication failures.
- Expired or revoked API keys.
- Invalid model versions.
- Missing metadata.
- Rejected images.
- Account posting limits.
- Unexpected API responses.
- Partial upload failures.

Use bounded retries and appropriate backoff.

Do not retry permanent failures indefinitely.

Clearly distinguish temporary failures from failures requiring user attention.

# 18. Background Operation

After image preparation and approval, the application should be capable of running quietly in the Windows system tray.

Requirements:

- Minimal CPU usage while idle.
- Minimal RAM usage while idle.
- No loaded vision model.
- No unnecessary GPU allocation.
- Pause and resume controls.
- Queue progress indicator.
- Next scheduled release indicator.
- Account allowance indicator.
- Notification when user intervention is required.
- Notification when the queue is completed.

Consider optional Windows startup integration.

Consider optional prevention of system sleep while an approved queue is active.

Do not prevent system sleep without a user-configurable setting.

The computer must remain running for locally scheduled publishing.

If the application or computer is stopped, restore the persistent queue at the next launch.

# 19. Proposed User Interface

Keep the application straightforward.

Suggested primary sections:

## Dashboard

- Civitai connection status.
- Current posting allowance.
- Remaining posting allowance.
- Queue summary.
- Next scheduled release.
- Publishing activity.

## Scan and Prepare

- Folder selection.
- Scan controls.
- Image discovery progress.
- Batch detection results.
- Vision model preparation progress.

## Review

- Staged image batches.
- Thumbnail groups.
- Editable titles and descriptions.
- Verified model attribution.
- Approval controls.

## Publishing Queue

- Queue order.
- Scheduled release times.
- Current upload.
- Deferred posts.
- Failed posts.
- Pause and resume.

## History

- Published posts.
- Published URLs.
- Publication dates.
- Model versions.
- Duplicate detection records.

## Settings

- API key management.
- Vision model settings.
- Title and description instructions.
- Batch grouping settings.
- Release scheduling.
- Upload throttling.
- Recovery behavior.
- System tray behavior.

Avoid unnecessary animations, decorative complexity or unrelated functionality.

Prioritize an efficient workflow for reviewing hundreds of images.

# 20. Technology Candidates

These are proposals, not mandatory architectural decisions.

| Component | Candidate |
|---|---|
| Application language | Python |
| Desktop interface | PySide6 or another suitable local UI framework |
| Database | SQLite |
| Image metadata | Pillow and appropriate metadata parsers |
| Vision model | Qwen VL GGUF |
| Inference runtime | llama.cpp or compatible local runtime |
| GPU acceleration | CUDA |
| Authentication | Civitai API key |
| Credential storage | Windows Credential Manager |
| Publishing | Official API or MCP |
| Scheduler | Persistent local scheduling service |

Evaluate alternatives where they offer meaningful benefits.

Avoid unnecessary web servers, browser dependencies or heavyweight frameworks unless justified.

Document the reasons for major technical decisions.

# 21. Development Milestones

## Phase 0 — Technical Research and Validation

Complete this before substantial GUI development.

Verify:

1. Official API and MCP capabilities.
2. API key permissions.
3. Free-account compatibility.
4. Image upload functionality.
5. Multi-image posts.
6. Model-specific gallery attribution.
7. Embedded metadata preservation.
8. Account limit retrieval.
9. Draft post creation.
10. Draft persistence.
11. Whether draft creation or publication consumes posting allowance.
12. Safe retry behavior.
13. Remote post reconciliation.
14. Compatibility with civitai.red content.
15. Relevant licenses.

Produce a concise technical feasibility report.

Separate verified findings from assumptions.

Identify any blockers and propose alternatives.

## Phase 1 — Minimal Publishing Proof of Concept

Create a minimal test utility that can:

- Authenticate using an API key.
- Retrieve account usage limits.
- Resolve a target model version.
- Read metadata from sample images.
- Prepare a multi-image post.
- Create a draft or publish a test post when explicitly authorized.
- Return the Civitai post ID and URL.
- Verify model gallery attribution.

The first live test should use one small image batch.

Do not perform large-scale uploads during development testing.

Do not publish anything to the user's account without explicit approval.

## Phase 2 — Metadata and Batch Detection

Implement:

- Folder scanning.
- Metadata extraction.
- Image hashing.
- Batch detection.
- Model attribution.
- Duplicate identification.
- Manual grouping correction.

Test against actual image samples.

## Phase 3 — Local Vision Model Integration

Implement:

- Model selection.
- Quantized model loading.
- Representative image analysis.
- Structured title and description generation.
- Individual regeneration.
- GPU memory cleanup.

Benchmark on the user's hardware where possible.

## Phase 4 — Persistent Queue and Scheduler

Implement:

- Database schema.
- Queue state machine.
- Local release scheduling.
- Account limit enforcement.
- Upload throttling.
- Retry behavior.
- Multi-day continuation.
- Restart recovery.
- Duplicate-safe publication.

Build automated tests for the queue and scheduler before connecting them to live publishing.

Use simulated API responses for destructive or repetitive testing.

## Phase 5 — User Interface

Implement the review workflow, dashboard, queue, history and settings.

Prioritize usability and efficient bulk review.

## Phase 6 — Integration and Reliability Testing

Test scenarios including:

- 423 images grouped into approximately 200 posts.
- Daily allowance of 150 posts.
- Account allowance changing while the queue is running.
- Manual posts created outside the application.
- API rate limits.
- Internet disconnection.
- Application termination during upload.
- Application termination during publishing.
- Computer restart.
- Missed release times.
- Duplicate images.
- Missing metadata.
- Ambiguous model attribution.
- Failed image uploads.
- Failed vision model responses.

Use mocked or simulated Civitai services for large-scale testing.

## Phase 7 — Packaging

Only after the core application is proven reliable:

- Windows installation or portable distribution.
- Dependency management.
- Optional vision model download.
- First-run configuration.
- Documentation.
- Troubleshooting instructions.

Public distribution is not required for the initial release.

# 22. Acceptance Criteria

The project is successful when the user can:

1. Select a folder containing hundreds of finished images.
2. Automatically identify original generation batches.
3. Automatically resolve the intended Civitai model versions.
4. Generate relevant titles and descriptions locally.
5. Review and correct staged posts.
6. Approve the publishing queue.
7. Configure a release schedule.
8. Start automated publishing.
9. Continue using ComfyUI without the publisher occupying GPU memory.
10. Automatically remain within Civitai's posting and API limits.
11. Restart the computer without losing the queue.
12. Resume unfinished posts as account allowance becomes available.
13. Avoid accidentally publishing duplicate images.
14. Verify that posts appear in the intended model galleries.
15. Complete the entire process without paid AI APIs or mandatory subscriptions.

# 23. Explicitly Out of Scope

Do not implement the following unless the user separately approves them:

- GPM integration.
- ComfyUI custom nodes.
- Image generation.
- Image editing.
- Image upscaling.
- Cloud-hosted services.
- User account infrastructure.
- OAuth.
- Payment systems.
- Subscriptions.
- Automated comments.
- Automated likes.
- Automated engagement.
- Buzz spending.
- Model training.
- Social media integrations.
- Mobile applications.
- Cross-platform packaging beyond demonstrated requirements.

# 24. Instructions for ChatGPT Work

Act as a senior software architect and implementation agent.

Be proactive but do not expand the project unnecessarily.

Challenge questionable architectural decisions and identify simpler alternatives.

Prioritize actual implementation and testing over speculation.

Use available research and development tools efficiently.

Do not waste persistent reasoning or development resources repeatedly investigating questions that have already been conclusively answered.

Maintain a project record containing:

- Requirements.
- Architecture decisions.
- Verified API behavior.
- Outstanding questions.
- Implemented features.
- Test results.
- Known issues.
- Next development steps.

Create and maintain appropriate project documentation, such as:

- README.md
- REQUIREMENTS.md
- ARCHITECTURE.md
- API_VALIDATION.md
- DEVELOPMENT_STATUS.md
- TEST_PLAN.md
- AGENTS.md

Do not modify unrelated projects or existing production infrastructure.

Do not request the user's Civitai API key until an authenticated test genuinely requires it.

Never request that the user paste an API key into ordinary chat messages if a safer local configuration method is available.

Do not perform live publishing without explicit user approval.

When encountering uncertainty, investigate official documentation and source code before asking the user questions that can be resolved independently.

When a decision requires actual user input, consolidate the questions rather than repeatedly interrupting the workflow.

# 25. Initial Assignment

Begin with Phase 0.

Independently verify the current Civitai API and MCP capabilities.

Determine whether direct API integration or MCP is the better architecture for this application.

Pay particular attention to:

- Actual image uploading endpoints.
- Model gallery attribution.
- Free-account functionality.
- MediaWrite permissions.
- Account usage limits endpoint.
- Rolling posting limits.
- Draft creation and persistence.
- Immediate publishing.
- Metadata preservation.
- Safe recovery from uncertain upload results.
- API rate limiting.

Then establish the minimal proof-of-concept implementation.

Proceed with local development and simulated tests wherever possible.

Request explicit approval only when an actual authenticated or live publishing operation becomes necessary.

Do not spend substantial resources building the final GUI until the core publishing architecture has been validated.

The goal is to produce a reliable working application, not merely another development proposal.
