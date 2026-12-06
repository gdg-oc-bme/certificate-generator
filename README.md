# GDG Certificate Generator

This program automates certificate generation, Google Drive upload, and email distribution for GDG on Campus BME event participants or core team members.

The application currently supports:

* batch certificate generation from CSV files
* manual single-certificate generation
* previewing a certificate before exporting
* checked-in-only or all-registrants modes
* Unicode and Arabic name support
* automatic participant name capitalization
* optional Google Drive upload
* configurable certificate output format: PDF, JPG, or Both (PDF by default)
* email distribution with certificate attachments
* editable email subject/body templates
* HTML email formatting with plain-text fallback
* clickable links in email templates using raw URLs or `[text](url)` syntax
* preview of matched / missing / ambiguous recipients
* resend protection using previous send reports
* Gmail account confirmation before sending
* extra typed confirmation for larger sends
* automated tests and coverage

## Centralized issuance infrastructure — Issue #15

The Supabase registry provides centralized certificate reservations, atomic issuance,
individual issuer authorization, idempotent retries, and recovery fencing. Its source
and API contract are in [the infrastructure README](infrastructure/supabase/README.md).
The current hosted project is a separate development environment with
`REGISTRY_ENABLED=false`. Desktop integration belongs to Issue #16.

Operational documentation includes the [deployment procedure](infrastructure/supabase/DEPLOYMENT.md),
[administrator and recovery runbook](infrastructure/supabase/OPERATIONS.md),
[readiness checklist](infrastructure/supabase/READINESS.md), and
[isolated recovery rehearsal](infrastructure/supabase/rehearsal/README.md).
The reported successful registry-only rehearsal retains `safe_to_reopen=false`.

# Official desktop workflow — Issue #16

The startup chooser offers **Offline mode** for drafts, previews and guarded
legacy distribution, and **Official mode** for registry-confirmed work.
Official mode opens a compact sign-in window. After registry authorization,
the sidebar provides **Overview**, **Generate**, **Regenerate**, **Issuance
history**, **Distribution**, **Advanced recovery**, and **Settings**.
Issuance requires validated preparation and explicit confirmation. Login and
discovery perform no issuance.

Desktop regressions use synthetic data and simulated services. Separate synthetic
hosted and live Google acceptance is recorded in the [Issue #16 release readiness
record](docs/release-readiness-16-8-8.md). Official work uses a verified Windows
source installation with local NTFS storage for journals, staging and published
artifacts. See the [official workflow guide](docs/official-workflows.md).

**Legacy Offline Drive can make an existing private folder public by link.** It
can reuse a folder with the same name and add an `anyone` reader permission.
Avoid legacy Drive for existing folders or personal data pending separate
remediation. The Official Drive workflow verifies owner-only destinations.

# Features

1. Generate certificates for all eligible participants from a CSV file.
2. Generate a single certificate manually by typing a participant name.
3. Preview a certificate before generating the full batch.
4. Support accented Latin names, Turkish characters, and Arabic names.
5. Automatically capitalize participant name initials.
6. Create an output folder automatically using the event title and date.
7. Avoid filename collisions by generating unique output filenames.
8. Show progress during certificate generation.
9. Warn about duplicate names in the CSV.
10. Warn about very long names that may appear small on the certificate.
11. Upload generated certificate folders to Google Drive.
12. Generate certificates as PDF, JPG, or both.
13. Use PDF as the default output format for certificate generation.
14. Preview email distribution before sending.
15. Match generated certificates to recipients using normalized names.
16. Export a distribution report showing matched, missing, and ambiguous certificates.
17. Save and reload email subject/body drafts.
18. Send matched certificates by email through Gmail API.
19. Skip already-sent recipients using resend protection.
20. Show the connected Gmail account before final sending.
21. Require typed confirmation for larger email batches.
22. Send emails as HTML with a plain-text fallback.
23. Support clickable links in email templates using raw URLs or `[text](url)` syntax.
24. Generate email send reports after sending.

# Rules for contributing

1. Provide **informative** names for your commits, branches, and pull requests.
2. Always create a **branch** from `main` when starting work on a new issue. We do not want anyone committing directly to `main`, and this is also standard practice in enterprise development.
3. Do **NOT** merge until you get at least **2 approvals**. We are working on enforcing this rule.
4. Add or update **tests** whenever possible when introducing new functionality or changing logic.

# Git Workflow

1. Clone the repository to your machine. On the main page under the **Code** button you can find the clone options:

```bash
git clone https://github.com/gdsc-bme/certificate-generator.git
```

The SSH setup is recommended, since it is more secure and commonly used in companies.

2. Create a new branch, preferably with a name related to the issue you are working on:

```bash
git branch example-branch
git checkout example-branch
```
or
```bash
git checkout -b example-branch
```

3. When you are done, add your files for staging:

```bash
git add .
```

4. Commit your changes:

```bash
git commit -m "Your very informative commit message"
```

5. Push:

```bash
git push origin -u example-branch
```

For later changes on the same branch, you can simply call:

```bash
git push
```

6. Open a pull request on GitHub. Edit the description to reference the issue you are working on and wait for reviews.

7. As soon as your PR is approved, it can be merged.

# Running the Application

From the repository root in Windows PowerShell, use either source entry point
with the installed virtual environment.

```powershell
.\.venv\Scripts\python.exe -B .\main.py
.\.venv\Scripts\python.exe -B .\GUI.py
```

Choose **Open offline mode** to use the workflow below. Choose **Open official
mode** to sign in on a verified Windows source installation. The Windows
executable opens the same chooser and explains the Official restriction if
you select it. **Back to mode selection** in Offline and **Switch mode** in
the Official workspace return to the chooser.

On Windows, mode changes, sign-out and returns to the chooser preserve the
display containing the active window and fit within its work area. Scroll the
content on smaller windows. The Official sidebar and account header stay in
place while each workflow scrolls.
# How to Use

## Batch Generation from CSV

1. Open the app.
2. Select a CSV file.
3. Enter the event title.
4. Enter the event date in `DD/MM/YYYY` format.
5. Choose the eligibility mode:

   * `Checked-in only`
   * `All registrants`
6. Choose the output format:

   * `PDF`
   * `JPG`
   * `Both`
7. Click **Generate Certificates**.

The app will:

* read the CSV
* filter participants according to the selected mode
* normalize participant name capitalization
* warn about duplicates and very long names
* generate certificates into a new event output folder
* show progress during generation

## Manual Single Certificate

1. Enter the event title.
2. Enter the event date.
3. Type a participant name.
4. Choose the output format:
   * `PDF`
   * `JPG`
   * `Both`
5. Click **Generate Single Certificate**.

This is useful for:

* fixing a name manually
* generating a late certificate
* creating a certificate without preparing a CSV

## Preview a Certificate

1. Enter the event title.
2. Enter the event date.
3. Type a participant name.
4. Click **Preview Single Certificate**.

This creates a temporary preview and opens it so you can check the layout before generating a full batch.

## Email Distribution

1. Generate certificates first.
2. Click **Preview Email Distribution**.
3. Select the folder containing the generated certificates.
4. Review the summary:
   * total rows
   * eligible rows
   * recipients with valid email
   * skipped missing email
   * skipped missing name
   * skipped not checked in
   * matched certificate count
   * missing certificate count
   * ambiguous match count
5. Edit the email subject and body templates if needed.
6. Use placeholders in the templates:
   * `{full_name}`
   * `{event_title}`
   * `{event_date}`
7. The email body is sent as **HTML with a plain-text fallback** for better formatting in email clients.
8. You can include links in two ways:
   * paste a raw URL such as `https://example.com`
   * use Markdown-style link text such as `[here](https://example.com)`
9. Confirm the Gmail account shown before sending.
10. For larger batches, type `SEND` when prompted.
11. Send emails only after reviewing the matched recipients.

The app also saves:
* `distribution_report.csv`
* `email_draft.json`
* `email_send_report.csv`

When matching certificate files for email distribution, the app prefers the PDF version if both PDF and JPG exist for the same participant.

## Email Formatting and Links

Certificate emails are sent as **HTML emails with a plain-text fallback**.

This improves:
* paragraph spacing
* readability on desktop and mobile email clients
* presentation of links inside the email body

The email template editor still uses normal plain text input in the GUI.

Supported link formats:

* Raw URL:
  * `https://gdg.community.dev/gdg-on-campus-bme-budapest-hungary/`
* Custom clickable text:
  * `[here](https://gdg.community.dev/gdg-on-campus-bme-budapest-hungary/)`

Example:

```text
We uploaded the event photos.
Click [here](https://example.com/photos) to open the folder.
```
In the received email, `here` will appear as the clickable text.

# CSV Requirements

For checked-in-only generation, the CSV should contain:

* `First Name`
* `Last Name`
* `Checkin Date (UTC)`

For all-registrants mode, the app only requires:

* `First Name`
* `Last Name`

For email distribution, the CSV must also contain:

* `Email`

Recipients without an email address are skipped during distribution.

# Name Handling

The app automatically normalizes participant names by capitalizing initials.

Examples:

* `john doe` → `John Doe`
* `essa sweis` → `Essa Sweis`
* `abu-zeid` → `Abu-Zeid`
* `o'connor` → `O'Connor`

This is applied to:

* CSV-based generation
* manual single-certificate generation
* certificate preview

# Arabic and Unicode Name Support

The generator supports:

* accented Latin names
* Turkish characters
* Arabic names

Arabic names are handled using:

* `arabic-reshaper`
* `python-bidi`

The current setup uses Windows system Arial fonts for Arabic rendering.

# Certificate Output Formats

The generator supports three output modes:

* `PDF` — generates certificates as PDF files
* `JPG` — generates certificates as image files
* `Both` — generates both PDF and JPG versions

The default output format in the GUI is `PDF`.

Certificate preview remains image-based so you can quickly check layout before exporting.

# Google Integration

The app integrates with Google Drive for certificate uploads and Gmail for certificate distribution.

## Google Authentication Files

For a source installation, supply `client_secret.json` in the project
directory. The GUI uses the existing `token.json` for Drive and
`gmail_token.json` for Gmail there.

The Windows executable uses the current user's Windows Local AppData Known
Folder, normally `%LOCALAPPDATA%`. Create the following configuration directory
and place the downloaded **Desktop OAuth client** JSON there as `client_secret.json`.

```text
%LOCALAPPDATA%\GDGoC-BME\CertificateGenerator\GoogleOAuth\config\client_secret.json
```

The executable saves Gmail and Drive tokens separately as
`GoogleOAuth\tokens\gmail_token.json` and `GoogleOAuth\tokens\drive_token.json`
under the same application directory. These files persist across executable
extracts and upgrades. Source tokens are never imported automatically.
Keep configuration and tokens private. Never bundle or commit them.
To change the Gmail account, remove the Gmail token for the installation
you use and sign in again. Real OAuth acceptance for the executable is outstanding.

## Creating a Virtual Environment

A virtual environment (`venv` / `virtualenv`) allows you to manage different package installations for different projects.

Make sure you have the latest version of pip by running:

**Unix/macOS:**

```sh
python3 -m pip install --user --upgrade pip
python3 -m pip --version
```

**Windows:**

```sh
py -m pip install --upgrade pip
py -m pip --version
```

You can then run the following command to create the venv:

**Unix/macOS:**

```sh
python3 -m venv .venv
```

**Windows:**

```sh
py -m venv .venv
```

Activate it with the following:

**Unix/macOS:**

```sh
source .venv/bin/activate
```

**Windows:**

```sh
.\.venv\Scripts\activate
```

Finally, you can leave it with the following:

```sh
deactivate
```

## Gmail Sending Safety Checks

Before sending emails, the app will:

* show which Gmail account is currently connected
* ask for final confirmation before sending
* require typing `SEND` for larger batches (more than 10 participants at the same time)

This helps prevent sending certificates from the wrong Gmail account or sending a large batch accidentally.

# Installing Packages

The `requirements.txt` file contains the packages deemed necessary at the time of writing. However, this is subject to change.

```bash
pip install -r requirements.txt
pip install <package>
```

IMPORTANT: Each time you install a package locally, do not forget to add it to `requirements.txt`, preferably with the version as well.

# Freezing Packages

When you install packages locally and want to export them and their installed versions, you can use the following:

```bash
python -m pip freeze
```

This outputs package specifiers like the following:

```text
cachetools==5.3.3
pandas==2.2.1
pillow==10.2.0
pytest==9.0.2
python-bidi==0.6.7
arabic-reshaper==3.0.0
```

This can be used to amend the `requirements.txt`.

# Testing

The project currently includes 100+ automated tests covering certificate generation, GUI flows, email distribution, and Google Drive upload behavior.

The project includes automated tests for:

* date validation
* CSV parsing and eligibility filtering
* filename safety
* duplicate and long-name detection
* Unicode and Arabic handling
* certificate file generation
* GUI helper and action logic
* certificate distribution logic
* Gmail sending helpers
* Google Drive upload logic

Run the desktop regression tests in a fresh external directory.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$gdgTestTemp = Join-Path $env:TEMP ('gdg-desktop-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --basetemp $gdgTestTemp tests
```

The `tests` argument scopes collection to the desktop suite. Database scripts
under `infrastructure/supabase/tests` use the separate registry test workflow.

Run tests with coverage:

```bash
pytest --cov=GUI --cov=certificateEditor --cov=certificateDistribution --cov=driveUpload --cov-report=term-missing tests/
```

# Building the Windows Executable

Use an already available PyInstaller installation to build the Windows executable.
The executable supports offline drafts and guarded legacy distribution; official
issuance/recovery requires the verified Windows source installation. See
[rendering compatibility and packaging](docs/rendering-compatibility.md) for exact
environment/font requirements, historical profiles and acceptance limitations.

Build with the checked-in spec and run the executable smoke test.

```powershell
$gdgBuild = Join-Path $env:TEMP ('gdg-package-' + [guid]::NewGuid().ToString('N'))
$env:PYINSTALLER_CONFIG_DIR = Join-Path $gdgBuild 'cache'
$env:PYTHONDONTWRITEBYTECODE = '1'
.\.venv\Scripts\python.exe -B -m PyInstaller --noconfirm --workpath (Join-Path $gdgBuild 'work') --distpath (Join-Path $gdgBuild 'dist') '.\GDG Certificate Generator.spec'
$gdgExe = Join-Path $gdgBuild 'dist\GDG Certificate Generator.exe'
$gdgSmoke = Join-Path $gdgBuild 'smoke'
$gdgProcess = Start-Process -FilePath $gdgExe -ArgumentList ('--offline-smoke "' + $gdgSmoke + '"') -PassThru -WindowStyle Hidden
if (-not $gdgProcess.WaitForExit(90000)) { throw "Executable smoke timed out (test PID $($gdgProcess.Id))" }
$gdgReport = Join-Path $gdgSmoke 'smoke-result.json'
if (Test-Path -LiteralPath $gdgReport) { Get-Content -LiteralPath $gdgReport }
if ($gdgProcess.ExitCode -ne 0) { throw "Executable smoke exited with code $($gdgProcess.ExitCode)" }
```

## Feedback

If you have any feedback, please reach out to us on our [Discord](https://discord.gg/VAwkGyHmw9) and let us know!
