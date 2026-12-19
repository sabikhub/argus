# Argus

Argus is Nexity's employer-deployed Windows monitoring agent and web dashboard.
This repository is public. Never commit captured employee data, enrollment
credentials, production secrets, or other sensitive material. Redact test output
before posting it publicly in GitHub issues or discussions.

## Current verification task

Plan 6b-1 (screenshots) is implemented, but its Windows build and live behavior
are not verified yet. The portable checks pass on macOS; they do not compile the
Windows-only capture modules.

The Windows machine only needs to build and run the tests. No remote access to
that machine is required. Run the commands below, then paste the resulting text
file into the development session. Fix and retest one failure at a time.

## 1. Get the code on Windows

Use either Git or a ZIP. Git is recommended because later fixes can be fetched
without downloading and replacing the whole directory.

### Git

Install [Git for Windows](https://git-scm.com/download/win), then clone the
public repository without signing in:

```powershell
git clone https://github.com/sabikhub/argus.git
cd argus
git checkout master
git log -1 --oneline
```

When asked to fetch a later fix:

```powershell
cd <path-to-argus>
git pull --ff-only origin master
git log -1 --oneline
```

Do not download or capture test data into the Git working tree. If Git reports
local changes, stop and include the output of `git status --short` in the
results rather than deleting or overwriting those changes.

### ZIP

Open <https://github.com/sabikhub/argus> without signing in, select
**Code > Download ZIP**, and extract it. Open the extracted `argus-master`
directory in a terminal.

A ZIP does not include Git history or support `git pull`. Download a fresh ZIP
for each updated revision. The current revision is recorded in the build output
only when using Git; for a ZIP, also report the URL or revision you downloaded.

## 2. Install the Windows build prerequisites

Install these before running the checks:

- **Visual Studio 2022 Build Tools** with **Desktop development with C++**,
  including the MSVC compiler and a Windows 10/11 SDK.
- **Rust** through [rustup](https://rustup.rs/), using the
  `stable-x86_64-pc-windows-msvc` toolchain.
- **Git for Windows**, which supplies `bash` for the safety gate.

Open **Developer PowerShell for VS 2022** from the Start menu. Confirm the tools:

```powershell
cd <path-to-argus>\agent
rustc -vV
cargo --version
bash --version
```

`rustc -vV` must report `host: x86_64-pc-windows-msvc`. If it reports GNU, run:

```powershell
rustup default stable-x86_64-pc-windows-msvc
```

## 3. Run the Windows build checks

From **Developer PowerShell for VS 2022**, replace the path in the first command
and run this block. It records output in `argus-windows-build.txt` on your
Desktop:

```powershell
cd <path-to-argus>\agent
$results = "$env:USERPROFILE\Desktop\argus-windows-build.txt"
Start-Transcript -Path $results -Force
git log -1 --oneline
rustc -vV
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
cargo build --workspace
bash ./scripts/safety-gate.sh
Stop-Transcript
Write-Host "Results saved to $results"
```

If a command fails, stop at that failure and run `Stop-Transcript`. Paste the
complete `argus-windows-build.txt` content into the development session,
including the first `error[...]`, its source location, and the command that
failed. Do not modify or bypass `scripts/safety-gate.sh`.

For a ZIP, `git log -1 --oneline` will fail because there is no `.git` directory;
that is expected. Note the downloaded revision and continue with the remaining
commands.

A successful run must finish all five checks: formatting, Clippy with warnings
denied, all tests, a full workspace build, and the safety gate. A cross-compile
check from macOS is not a substitute.

## 4. Live verification after a green build

Do not start the installed-agent tests until the build checks above pass. Follow
**HANDOVER.md, section 9** on an authorized staging Windows device against the
staging server. That checklist covers:

- LocalSystem helper launch, named-pipe authorization, and administrator control.
- Initial, scheduled, alert, and manual screenshots on all monitors.
- DXGI capture, forced GDI fallback, monitor changes, and access loss.
- WebP dimensions/orientation, privacy graying, fail-closed metadata, and lock
  behavior.
- Offline/restart idempotency, dashboard galleries, and resource usage.

Record actual results rather than assumed passes. Do not suppress an OS capture
indicator or call `SetWindowDisplayAffinity`. Video, H.264, keystrokes, and OCR
belong to Plan 6b-2 and are not part of this verification.

Copy logs and screenshots to a separate results folder outside the repository.
Redact employee content and credentials before sharing; build diagnostics are
normally sufficient for the first failure.
