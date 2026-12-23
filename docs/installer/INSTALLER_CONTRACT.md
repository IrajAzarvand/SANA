# SANA Installer Contract

This document defines the agreed behavior of `scripts/sana_installer.sh`.
The installer remains independent from `scripts/deploy_sana.sh` and
`scripts/reset_sana_db.sh`; those scripts are reference material only and
must not be modified by installer work.

## Canonical installation roadmap (Stages 0–12)

The following numbering is the authoritative project roadmap and must be used
in plans, status reports, logs, state metadata, and user-facing progress.
Internal bootstrap implementation phases use separate identifiers (B1, B2,
B3, ...) and must never be presented as replacements for these official stages.

0. Design and installation contract: configuration, paths, logging, recovery,
   safety boundaries, metadata, and encryption policy.
1. Initial server inspection: operating system, architecture, resources,
   network/DNS, ports, services, packages, and existing installations;
   read-only.
2. System preparation: APT indexes, base tools, and required dependencies,
   without unintended upgrades or removals.
3. Service account and filesystem layout: SANA paths, service users/groups,
   ownership, and permissions.
4. Application runtimes: an isolated shared Python base runtime. Release-local
   Python dependencies are prepared with each staged release in Stage 8.
   Node.js is a frontend build-time dependency, not a required server runtime;
   the preferred release artifact contains prebuilt frontend assets.
5. Database: PostgreSQL/PostGIS, database role, database, and access; never
   reset or delete an existing database.
6. Traccar: exact Manifest-approved version (currently 6.16.0), service,
   loopback-only web/API binding, first-admin registration, and API credentials.
7. GPS service: isolated Python environment/dependencies, Traccar connection,
   and `sana-gps` systemd service.
8. SANA release acquisition and preparation: download, integrity/version
   validation, dependencies, frontend build/artifacts, and staged release.
9. Application/database configuration: environment and encrypted secrets,
   migration audit, and execution of approved migrations only.
10. Services and web access: Gunicorn, Nginx, systemd, optional public
    domain, DNS/network diagnostics, TLS issuance and renewal, firewall, and
    resumable public-access configuration. The detailed approved behavior is
    defined in [DOMAIN_TLS_DIAGNOSTICS.md](DOMAIN_TLS_DIAGNOSTICS.md).
11. Startup and final health checks: API, panel, database, Traccar, GPS,
    permissions, and service health.
12. Installation maintenance: upgrade, repair, status, backups, restore, and
    controlled uninstall.

Current automatic installation maps B1 to official Stage 1, B2 to
Stage 2, B3 to Stage 3, and B4 to a partial contribution to Stage 4. It then
continues through the database-engine and database-provision substages of
official Stage 5, followed by Traccar installation and API verification in
official Stage 6. The no-argument entry point therefore owns the complete
fresh-host path through a healthy Traccar API; later GPS, SANA release,
application, web, and final-health stages remain separate roadmap work.
The persistent State retains stable internal stage identifiers and records
the official stage currently receiving a contribution (`current_stage_number`).
The `completed_stage_numbers` list contains only official stages whose full
scope is complete. B4 remains a partial contribution and must not add 4 to
the completed list; the database-engine substage likewise does not complete
Stage 5 until database provisioning succeeds. Successful Traccar setup
completes Stage 6. A partial contribution never marks its containing official
stage complete.

## Live operation progress and terminal behavior

Every supervised long-running command is executed through the shared
`run_tracked_command` runner. The runner records a safe, human-readable
operation label, writes start/completion/failure events to the private run log,
and displays a live terminal spinner when a controlling terminal is available.
Native transfer progress is preferred when the underlying tool can report it
reliably (for example, curl's progress bar for release downloads). The installer
must never invent a percentage for operations that do not expose measurable
progress; those operations show activity and their current operation label
instead. Without an interactive terminal, the same start/completion/failure
events remain in the run log and normal command output remains on standard output/error;
it is not copied into the report.
Stage start and completion are also reported explicitly with the canonical
official stage number and name (for example, Stage 6/12 — Traccar). Progress rendering
must not weaken child-process supervision, interruption cleanup, or log
permissions.

## Automatic entry point and completed phases

Running `sudo bash scripts/sana_installer.sh` without arguments is the
canonical one-command entry point. It automatically executes every approved
phase that has been implemented, in the agreed order. As later phases are
designed, approved, and implemented, they are added to this same flow; the
administrator must not manually chain diagnostic commands.

The currently completed bootstrap phase B1 (host diagnostics and Manifest audit) performs these actions automatically:

1. Requires root and acquires the global installer lock.
2. Creates a private per-run log and records the operation.
3. Runs read-only host, resource, network, package-manager, firewall,
   service, filesystem, PostgreSQL, and listening-port diagnostics.
4. Resolves the latest stable GitHub Release through the GitHub API and downloads
   only its `manifest.json` Release asset; validates the product version, source
   package name/checksum, and pinned Python metadata without cloning the repository.

Bootstrap phase B1 is strictly read-only with respect to the host: it does not
refresh APT indexes, install/upgrade/remove packages, or change services,
firewall rules, databases, or application files. After the administrator
accepts a fresh installation or explicitly approves adoption, it creates the
initial installer metadata required for safe stage journaling. APT index
freshness is checked and refreshed only in official Stage 2. The lock is
released automatically when the process exits. If the stable Release or its
manifest is unavailable or invalid, the run stops safely before Stage 2.

## Bootstrap phase B2 — base system prerequisites (official Stage 2 contribution)

After bootstrap phase B1 succeeds, the same no-argument installer automatically performs
bootstrap phase B2. It installs only missing packages from this fixed baseline list:

- Download and trust tools: `curl`, `git`, `wget`, `ca-certificates`,
  `gnupg`, `unzip`, and `xz-utils`.
- Python source-build toolchain: `build-essential`, `pkg-config`,
  `libssl-dev`, `zlib1g-dev`, `libbz2-dev`, `libreadline-dev`,
  `libsqlite3-dev`, `libffi-dev`, `liblzma-dev`, and `libncurses-dev`.

Before installation, APT simulates the exact missing-package request. The
installer blocks if APT proposes any removal or upgrade of an installed
package. It uses `--no-install-recommends --no-upgrade --no-remove`, checks
package-manager locks, and verifies every requested package after installation.
A second run is idempotent and installs nothing when the prerequisites are
already present. No third-party APT source is added.

PostgreSQL/PostGIS, Node.js/npm, Java, Traccar, Nginx, and SANA itself are
explicitly excluded from Stage 2. Node.js is build-time tooling; the target
server does not install it when the release artifact already contains the
prebuilt frontend. If a future release contract requires an on-host frontend
build, its pinned Node.js tooling must be handled explicitly during Stage 8.
Stage 2 does not
create SANA configuration, secrets, or authoritative installation state, and
does not change application releases, service activation, firewall rules, or
databases.

## Bootstrap phase B3 — service account and filesystem (official Stage 3)

After B2 and before the Python runtime build, the no-argument installer
automatically performs B3. This phase contributes to official Stage 3 and
creates one dedicated SANA Linux system account:

- User and primary group: `sana:sana`.
- System UID/GID: below 1000.
- Login shell: `/usr/sbin/nologin`.
- Home: `/nonexistent`, with no home directory created.
- Password: locked; the account is not an administrator or database role.

The backend and GPS worker are intended to run under this operating-system
identity. The PostgreSQL role `sana_user` is separate and unchanged. Traccar
continues to use its own package/service identity; this phase does not create,
adopt, or modify a Traccar account.

The managed directory layout is:

| Path | Owner | Mode | Purpose |
| --- | --- | --- | --- |
| `/opt/sana` | `root:root` | `0755` | Application root |
| `/opt/sana/releases` | `root:sana` | `0750` | Immutable release trees |
| `/opt/sana/runtimes` | `root:sana` | `0750` | Shared isolated runtimes |
| `/opt/sana/.staging` | `root:sana` | `0750` | Protected staging workspace |
| `/var/lib/sana` | `sana:sana` | `0750` | Persistent application data |
| `/var/log/sana` | `sana:sana` | `0750` | Application service logs |

The already-managed installer metadata remains under `/etc/sana`; its
root-only permissions and encrypted secrets are not relaxed for the service
account. This phase does not create Traccar paths, application releases,
virtual environments, systemd units, databases, or firewall rules.

The read-only `--plan-service-filesystem` command reports the account and
directory changes without creating the service account or managed paths.
`--prepare-service-filesystem` performs the operation. It creates only missing
accounts and directories, then verifies their numeric ownership, modes, locked
password state, primary group, home, and non-login shell. On rerun, an already
compliant account and directory layout are reused without changing their
ownership or permissions.

Existing users/groups must already match the dedicated system-account
contract. Existing managed paths must be real directories with the exact
expected owner, group, and mode. Symlinks, non-directory paths, non-system
accounts, unlocked users, or mismatched ownership/permissions cause a safe
failure. The installer does not recursively chown/chmod, overwrite unknown
paths, or attempt an automatic repair of an existing installation. Such
conflicts require explicit administrator review before proceeding.

B3 records internal stage identifier `service-filesystem` and official Stage
number 3 in the persistent State journal. It does not install packages or
change application, Traccar, database, service, network, or firewall state.

## Bootstrap phase B4 — isolated Python base runtime (partial Stage 4 contribution)

The no-argument installer continues automatically after B3 (official Stage 3)
and installs the exact Python patch version pinned by the selected stable
Release manifest. This is bootstrap phase B4 and contributes to official
Stage 4, but does not complete the full scope of Stage 4.
It downloads the official Python.org source archive, verifies its SHA-256,
builds it under a temporary staging directory, verifies the interpreter,
standard-library modules, and pip, then atomically publishes it under
`/opt/sana/runtimes/python-<series>`. An existing runtime is reused only when
its exact version and required modules/pip pass verification; a mismatched or
incomplete runtime is never overwritten automatically. The Ubuntu system
Python, PATH, and interpreter symlinks remain unchanged.
When an interactive terminal is available, the source download displays a live
curl progress bar directly in that terminal. During compilation, compiler
command output is streamed to standard output/error so long-running build
activity remains visible. Neither command output nor arbitrary diagnostic
output is copied into the persistent report, including in non-interactive
runs; only explicit operational events and sanitized failure messages are
retained.

Python source-build prerequisites are installed only when missing, after APT
simulation. Package upgrades and removals remain prohibited. Failed builds
retain diagnostic workspace when needed; successfully published runtimes are
not silently replaced.

The runtime is a shared base interpreter, not a shared application
environment. The release-specific virtual environment and locked Python
dependencies belong to the SANA release preparation work in official Stage 8;
they are not part of B4. After a verified SANA Release archive is extracted
and its backend lockfile is staged, the installer creates
`releases/<version>/backend/.venv` using that runtime, installs the exact
backend lockfile dependencies, runs `pip check`, and only then publishes the
venv into that release. Every SANA release has a separate venv. A valid
existing release venv is reconciled against its own lockfile; an incomplete,
symlinked, or Python-version-mismatched venv is not overwritten. The release
venv helper is exercised independently in CI with two separate release
fixtures until the full artifact-staging phase is implemented.

Node.js/npm is used to install locked frontend dependencies and build the
React/Vite panel. It is not a long-running SANA server runtime. The preferred
deployment contract is to build the panel in the release/CI environment and
ship the resulting static assets, so the target server does not need Node.js.
Stage 8 must validate the presence and integrity of those built assets; if
on-host building is ever selected instead, the pinned Node.js toolchain must
be installed and removed/retained under an explicit Stage 8 plan.

The explicit `SANA_INSTALLER_MANIFEST_URL` override is reserved for
controlled development and CI tests; normal production runs resolve the
latest stable GitHub Release themselves.

### Release Manifest validation and trust boundary

The installer treats the Release Manifest as untrusted input until validation
has completed. Manifest schema v2 validation must:

- Reject duplicate JSON keys, non-standard JSON constants, non-object roots,
  invalid UTF-8/JSON, and files larger than 256 KiB.
- Require exact JSON types for security-sensitive integer, Boolean, list, and
  string fields; Boolean values must not be accepted as integer ports.
- Accept only canonical HTTPS URLs for the expected upstream hosts and paths.
  URLs containing credentials, explicit ports, parameters, queries, or
  fragments are rejected.
- Bind the downloaded Manifest's `product.release_tag` to the stable Release
  tag selected through the GitHub Releases API.
- Validate the exact Traccar release asset name and URL, Python source archive,
  checksum page, managed runtime prefix, and SHA-256 formats.
- Permit a missing SANA archive checksum only for an explicitly selected,
  commit-pinned development/CI Manifest whose source commit is the documented
  test sentinel. A normal GitHub Release must always provide a valid SHA-256.
- Fail closed on every missing, malformed, unsupported, or inconsistent field.

The test override must reference a full 40-character commit SHA under the
official SANA repository. It is not a production Release selector. Release
Manifest and artifact downloads use HTTPS; artifact checksums protect the
downloaded payload against corruption or substitution relative to the selected
Manifest. If a detached Manifest signature is introduced by the Release
pipeline, the installer must verify it against a separately pinned trust key
before accepting the Manifest; HTTPS alone is not a detached signature.

## Operating modes

The normal installer entry point will determine whether to perform a fresh
installation, resume an incomplete installation, or upgrade an existing
installation. Administrators should not have to select these modes manually.

- A fresh host starts the initial installation flow.
- A saved incomplete state is checked against the real host state; completed
  stages are revalidated before continuing.
- A complete installation is checked for a newer stable GitHub Release and
  upgraded when one is available.
- An existing/manual installation without installer state is detected and
  assessed first. The administrator must approve adopting it before the
  installer creates authoritative state or changes it.

The full automatic installation flow will ask only for information that
cannot be discovered, such as the public domain, and secrets such as the
initial `sana_user` password. During fresh-install acceptance, the installer
asks for the optional public domain. An empty answer means the later web/network
stage must resolve and use the server's reachable IP address as the SANA access
host; it must not substitute a made-up or default domain or request a public
CA certificate for that IP by default. When a domain is supplied, the installer
must verify DNS and public reachability before certificate issuance. DNS, port,
firewall, routing/NAT, Nginx, and ACME failures are diagnosed independently;
findings and approved actions are recorded, and unresolved web-access work must
not prevent unrelated later installation stages from completing. The installer
must distinguish overall installation completion from public HTTPS readiness.
It must show the selected access URL before applying public web/SSL configuration.
The full diagnostic, approval, continuation, reporting, certificate-renewal,
and Stage 10 retry contract is defined in
[DOMAIN_TLS_DIAGNOSTICS.md](DOMAIN_TLS_DIAGNOSTICS.md).

The initial PostgreSQL role `sana_user` is intentionally provisioned with
`SUPERUSER` and full PostgreSQL privileges for the first project bring-up.
This is a temporary project decision, not the desired long-term least-privilege
design; revisit it after SANA is operational. The password is requested
interactively at the database-provisioning stage, with terminal echo disabled
and confirmation entered a second time. It must never be passed in command-line
arguments or environment variables, echoed, logged, or written to plaintext
persistent files. It is stored only in the existing encrypted
`/etc/sana/secrets.env.cred` payload; any plaintext staging is restricted to
a root-only transient workspace under `/run` and removed after encryption.

## Release metadata

The latest stable GitHub Release is the source of truth for the SANA version
and its compatible component versions. The product manifest declares the
backend, panel, GPS worker, map, Traccar, Python, Node.js, Java, and
PostgreSQL/PostGIS compatibility. The installer must not infer missing
version requirements. A missing, invalid, or unsupported manifest blocks
installation or upgrade.

Downloads are verified automatically using publisher-provided checksums or
signatures where available. Invalid or incomplete artifacts are never used.

### Manifest schema v2

The Release manifest uses schema version 2. In addition to immutable release
and artifact metadata, it declares the component dependency graph, supported
runtime/database versions, service endpoints and default ports, exposure
intent, firewall safety policy, package-manager policy, existing-component
reuse policy, and recovery policy. The installer validates these declarations
before it plans or performs installation work. Unknown or unsupported schema
versions are rejected; the installer must not guess missing compatibility or
network requirements.

The manifest describes defaults and product policy, not the live server's
chosen settings. For example, PostgreSQL's declared default port is 5432, but
the installer must discover and preserve an existing configured port when it
is compatible. The same applies to application paths, service bindings,
existing SSH ports, and firewall rules. Actual per-host values belong in the
server-local installer configuration and observed state, never in the
published Release manifest.

Internal services (PostgreSQL, the SANA backend, and Traccar's management
endpoint) are not public endpoints by default. Nginx is the public reverse
proxy. SSH is discovered from the active host and must never be assumed to
use port 22. Device-protocol ports for Traccar are separate from its web/API
management endpoint and must not be opened merely because Traccar is installed.
The firewall policy is least-privilege: preserve existing rules, never flush
rules, protect active SSH access, back up before changes, verify access after
changes, and roll back a failed firewall change.

### Autonomous diagnosis and recovery

The installer must make decisions from observed reality, not from a single
state file or an assumed clean host. Before continuing, repairing, adopting,
or upgrading, it inventories relevant services, processes, package versions,
ports/listeners, configuration files, filesystem paths, database presence,
firewall manager/rules, and SANA release directories. It compares those
observations with the selected Release manifest, local configuration, and
saved installation state.

The decision engine chooses the least disruptive valid path:
- reuse a compatible, healthy component without reinstalling it;
- resume a verified incomplete stage;
- repair a missing or damaged generated artifact when its source and recovery
  procedure are known;
- adopt an existing manual installation only after explicit approval;
- prepare a side-by-side replacement when an incompatible version must change
  and parallel installation is supported;
- stop and explain the conflict when safe automated reconciliation cannot be
  established.

A failed stage must leave enough evidence to classify the failure and choose
a retry, repair, resume, or rollback path. Before retrying, the installer
checks whether the previous attempt partially changed the host. It must not
repeat a non-idempotent operation blindly. It verifies each action's outcome,
updates state atomically only after successful validation, and rechecks the
real host before trusting a recorded completion.

The installer should recover automatically from ordinary transient failures
(network timeouts, interrupted downloads, stale package indexes, incomplete
temporary build directories, and interrupted staging) when it can safely
retry or rebuild without overwriting user data. It should retain logs and
failed artifacts needed for diagnosis. If it encounters ambiguous ownership,
unknown configuration, incompatible data formats, possible data loss, or a
firewall change that could cut off administrator access, it stops before the
risky action and requests approval or provides a precise recovery plan.

The installer is distributed as a standalone script. It must not clone the
Git repository or download the full source tree merely to inspect dependencies.
It resolves the latest stable GitHub Release using the GitHub Releases API,
downloads that Release's `manifest.json` asset and validates it. The manifest
contains the exact SANA source archive name and SHA-256; later stages download
only that archive and other required component artifacts, never the full Git
repository. A manifest URL
override may be used for controlled development/CI tests; it must remain
HTTPS and point to this repository's `release/manifest.json` on its raw-content
host. Such a test override may omit the final package checksum/source commit;
the audit must label that checksum as absent and must not claim package
integrity verification or authorize package download/installation. A published
Release asset may not omit either value. If no stable Release
exists or the manifest is missing/invalid, installation is blocked rather
than silently falling back to a branch or local checkout.

## Reuse of existing components

Installed components that satisfy the selected release manifest and pass
health/compatibility checks are retained. They are not reinstalled merely
because the installer is running. Only missing, incompatible, or explicitly
changed components are installed or repaired.

Traccar must use the exact version approved by the selected SANA release
manifest. The current development baseline is Traccar 6.16.0.

## Filesystem contract

- `/opt/sana/releases/<version>`: immutable application release contents.
- `/opt/sana/current`: pointer to the currently active release.
- `/opt/sana/runtimes`: isolated language runtimes; never replace system
  interpreters or alter system PATH/symlinks.
- `/etc/sana/installer.conf`: non-secret installer and installation
  configuration, created and progressively populated by the installer.
- Installer-owned metadata directories `/etc/sana` and
  `/var/lib/sana-installer` must be root-owned and mode 0700. Existing
  directory permissions are validated but never silently changed; an unsafe
  mode stops the installer for explicit administrator review.
- `/etc/sana/secrets.env.cred`: encrypted secrets credential, root-owned
  and mode 0600; plaintext secrets are never persisted here.
- `/var/lib/sana-installer/state.json`: machine-readable installation state.
- `/var/log/sana-installer`: per-run logs, with restrictive permissions.
- `/var/lib/sana`: persistent application data, separate from release code.

The pinned Python interpreter is installed independently of Ubuntu's system
Python under `/opt/sana/runtimes/python-<series>`. It is a shared base runtime
when compatible with the selected SANA Release; it is not itself a virtual
environment and it must never replace or relink the system interpreter.

Each SANA release has its own Python virtual environment at
`/opt/sana/releases/<version>/backend/.venv`. The installer creates it using
the selected compatible runtime and installs that release's locked backend
dependencies from `backend/requirements-production.lock`. Different releases
must not share site-packages or a virtual environment. A release's Python
environment is prepared before activation, validated independently, and
retained with that release so rollback restores the matching application code
and dependencies. Compatible underlying Python runtimes may be shared.

PostgreSQL and Traccar retain their own service/data locations; application
release cleanup must never delete their data.

## Approved encryption baseline (Stage 0)

The installer uses a deliberately simple first protection layer. It must not
require an administrator to type a decryption passphrase after every reboot.

### Secrets at rest

- The persistent secrets file is
  `/etc/sana/secrets.env.cred`, encrypted with `systemd-creds` using the
  host key (`--with-key=host`). It is root-owned, mode 0600, and never
  committed to Git or written to ordinary logs.
- Plaintext secrets exist only transiently in a root-only directory under
  `/run` (normally tmpfs), with mode 0600, while the installer creates,
  updates, or validates credentials. Temporary plaintext is removed on both
  success and handled failure.
- systemd services consume the encrypted file through
  `LoadCredentialEncrypted=` and read the resulting credential from
  `$CREDENTIALS_DIRECTORY`. The application must parse the credential as
  data; it must never `source`/execute it or put secret values in command-line
  arguments, logs, status output, or world-readable environment files.
- The host-key approach supports unattended service startup. It is intended
  to prevent casual reading of the stored file and provide a basic at-rest
  protection layer; it does not protect secrets from root or a fully
  compromised running host, and it is not a substitute for full-disk
  encryption.

### Backup encryption and recovery

- Backups containing configuration, credentials, or database contents are
  encrypted before being copied to external or off-host storage.
- Use `age` recipient-based encryption: the server stores only the public
  recipient key; the corresponding private recovery key is kept off the
  server in a separate safe location. The private key must never be placed
  beside encrypted backups or in the installer secrets file.
- The installer must verify that an encrypted backup can be decrypted and
  validated before considering the backup complete. If no recovery recipient
  is configured, off-host export of sensitive backups is blocked; local
  protected backups may be retained according to the backup policy.
- Recovery instructions must explain that restoring onto a replacement host
  requires the off-host age private key and re-encryption of service
  credentials for that host.

### Transport, disk, and artifact integrity

- Public panel/API traffic uses HTTPS. Traccar's management API and
  PostgreSQL remain on loopback/private interfaces unless a later approved
  topology explicitly requires remote access; remote database connections
  must use TLS.
- Full-disk LUKS encryption is optional and is not a default installer
  requirement. It may be enabled by the server administrator separately.
- SHA-256 checksums and detached signatures, when published, verify artifact
  integrity/authenticity. They are not confidentiality encryption; the
  installer must not describe them as such.
- Release downloads continue to use HTTPS and the strict Manifest validation
  rules above.

### Safe migration and operational rules

- The installer must detect legacy plaintext `/etc/sana/secrets.env` and
  must not silently continue using it as the final storage format.
- Before conversion, the installer creates and verifies a recoverable
  encrypted copy, then creates the canonical encrypted credential and verifies
  a decrypt/parse round trip. Only after both encrypted copies validate may the
  legacy pathname be removed.
- Before conversion, systemd unit files are checked for references to the
  legacy plaintext path. If a service still references it, migration stops
  before changing either file; service definitions must first be converted to
  `LoadCredentialEncrypted=`. New SANA service units must use the encrypted
  credential contract from their first installation.
- If encryption, backup verification, or credential round-trip validation
  fails, the original file is retained and the installer stops without
  changing service configuration. Legacy plaintext secrets snapshots are
  converted to encrypted snapshots before the corresponding plaintext
  snapshots are removed. Plaintext legacy files are never copied into new
  persistent migration snapshots or logs.
- The installer must not claim secure physical erasure of old plaintext
  blocks on SSDs; after successful conversion it removes the legacy pathname
  and restricts access to any remaining filesystem-level remnants.
- Encryption/decryption commands must be supervised, errors must not echo
  secret contents, and cleanup must run on normal exit, INT, TERM, and failure.

Implementation status at installer 0.20.24: the metadata manager stores
the canonical secrets payload in `/etc/sana/secrets.env.cred` using
`systemd-creds --with-key=host`, decrypts only into a private `/run`
workspace, verifies every encryption round trip, and keeps metadata recovery
snapshots encrypted. Legacy plaintext secrets and legacy plaintext metadata
snapshots are converted only after encrypted recovery copies validate. If a
systemd unit still references the legacy path, conversion stops without
changing the service or removing the original file.

The installer does not yet generate the final SANA systemd service units.
When those units are implemented in the services/web stage, they must use
`LoadCredentialEncrypted=` and read the credential from
`$CREDENTIALS_DIRECTORY`; this integration remains a required follow-up
before production services consume application secrets.

## Versioned local metadata and safe migration

The installer-local metadata is versioned independently from the Release
manifest:

- `/etc/sana/installer.conf` uses `CONFIG_SCHEMA_VERSION=1` and records the
  Manifest schema and metadata revision it was reconciled against. It remains
  a restricted `KEY=value` data file; the installer parses it with a
  non-executing parser and never evaluates or sources it as shell code.
- The encrypted `/etc/sana/secrets.env.cred` payload contains the
  logical secrets schema header `# SANA_SECRETS_SCHEMA_VERSION=1`.
  Secret assignments are parsed as data after controlled decryption, never
  sourced, and their values are never printed in status output or logs.
- `/var/lib/sana-installer/state.json` uses state schema version 2 and records
  the Manifest schema/revision used for the installation.

Every normal automatic install/resume/upgrade run validates an existing
metadata set before continuing. A completely uninitialized host remains
uninitialized; diagnostics and bootstrap phases do not create metadata.
A complete existing set is checked for file type, symlinks, root ownership,
restrictive permissions, schema support, duplicate keys, value syntax,
PostgreSQL identifiers, domain syntax, port ranges, and state structure.
Restrictive file permissions may be tightened only for root-owned regular
files with a single hard link. Existing directory permissions are never
changed automatically because /etc/sana may also contain files consumed by
running services; group/other-writable metadata directories are rejected for
manual review. Symlinks, non-root ownership, hard links, and unsupported future
schemas are never overwritten or rolled back automatically.

Legacy metadata without schema markers is migrated in place only after all
three files validate. This includes legacy config without a config schema,
secrets without a schema header, and state schema 1. Existing values and secret
contents are preserved. Before migration, a complete three-file snapshot is
created with one shared timestamp and root-only permissions; writes use staged
temporary files and atomic replacement. If a migration write fails, the
original files are restored from that snapshot. After successful
reconciliation, the installer also refreshes a complete protected snapshot
whenever validated metadata differs from the latest valid snapshot. This
captures administrator-edited settings before subsequent installer operations
and avoids duplicate snapshots for unchanged metadata. The metadata recovery
store retains only the three newest complete, validated snapshots (the current
snapshot and its two predecessors). Older valid snapshots are pruned only after
a newly created snapshot passes full validation. Safe, incomplete or invalid
managed snapshot remnants are also removed at that point; files with unexpected
ownership, type, links, or permissions cause pruning to fail closed. All three
members of each retained snapshot share one suffix and are kept root-only.

During reconciliation, a missing or structurally corrupt metadata member may
be recovered only from a complete, matching, protected backup snapshot created
by the installer. The entire snapshot is validated before any live file is
replaced. The three files are restored in deterministic order using atomic
per-file replacement; the complete live set is then revalidated and compared
with the selected snapshot before recovery is reported successful. If the
process is interrupted between replacements, the next reconciliation detects
the still-invalid set and retries from a complete validated snapshot. Stale
atomic-write temporary files are removed only after the live set validates,
and only when they are root-owned regular single-link files with mode 0600;
their parent directories are synced after cleanup. The newest valid complete
snapshot is preferred; incomplete, unsafe, or invalid snapshots are skipped.
If no valid snapshot exists, the installer stops without recreating files or
guessing secret values. A detected future schema always
causes a safe stop and is never silently downgraded.

Validated non-secret settings are loaded as data, not evaluated. The bootstrap
diagnostics use the configured PostgreSQL database and role names rather than
assuming defaults. The current manifest and runtime layout require
`SANA_INSTALL_ROOT=/opt/sana`; a different saved root is preserved and causes
a safe stop rather than being silently replaced or ignored. Other saved port
and domain choices are validated and preserved for the later service/network
stages; those stages do not yet install or reconfigure services.

The initial metadata set is created only after installation/adoption has been
accepted. Creation is all-or-nothing; a failed initialization removes any
partial files it created. `--status` validates and reports schema/status
information without displaying configuration values or secrets.

## Explicit metadata acceptance commands (current bootstrap implementation)

The versioned metadata manager is exposed through two explicit, root-only
commands so that its initialization function cannot remain unreachable:

- `sudo bash scripts/sana_installer.sh --initialize-installation` is for a
  genuinely fresh host. It validates the selected Release manifest, performs
  read-only host diagnostics, checks for existing SANA/Traccar footprints,
  and asks `Do you want to initialize SANA? [y/n]:` and accepts `y`/`Y` (or `yes`)
  before creating metadata; `n`/`N` cancels without creating metadata.
- `sudo bash scripts/sana_installer.sh --adopt-installation` is for an
  existing manual SANA/Traccar installation without installer metadata. It
  requires a detected SANA release/Traccar path or matching service unit,
  asks the administrator to verify the domain, database/role, PostgreSQL,
  backend, Traccar, SSH, and Nginx ports, runs read-only diagnostics using
  those selected values, and asks for a `y/n` confirmation before creating
  metadata. Adoption records `operation=adopt`; it does not install,
  rewrite, restart, or remove application components.
- Adoption requires explicit values for every currently supported service
  port and the database/role identifiers. The installer validates these
  values and refuses to guess them from manifest defaults.
- If any metadata file already exists, either command reconciles rather
  than reinitializing it. A missing or corrupt member is restored only from a
  complete, validated installer backup snapshot; unsafe paths and unsupported
  future schemas still stop safely.
- Both commands require a controlling terminal for acceptance. Non-interactive execution stops before metadata creation; a negative answer
  cancels, and invalid answers are re-prompted.
- Metadata creation remains all-or-nothing with root-owned, mode-0600 files.
  The initial state records either `install` or `adopt`.

The no-argument entry point uses the same guarded acceptance flow automatically:
when no installer metadata exists, it detects whether the host is fresh or has
an existing SANA/Traccar footprint, then invokes the corresponding fresh-install
or adoption confirmation before creating metadata. Existing metadata is
reconciled and recovered only under the protected-snapshot rules. These
acceptance steps do not bypass the later host-reconciliation or application
installation stages.

## Installer console output

Ordinary log, warning, and error messages are printed without repeating the
installer filename as a prefix. Stage labels, explicit warning/error markers,
and live progress indicators remain visible so operators can identify the
current operation without redundant script-name noise.

## State and resumability

The state file is separate from human-readable logs. It records the state
schema version, installer version, installation/operation status, installed
SANA and component versions, completed stages, and current stage.

The bootstrap, diagnostic, dependency-planning, and isolated-runtime commands
must not create `/etc/sana/installer.conf`, `/etc/sana/secrets.env.cred`, or the
authoritative `/var/lib/sana-installer/state.json`. They may create only the
run-log directory and process lock needed for a mutating operation. The
configuration, secrets file, and initial `in_progress` state are created only
after the administrator accepts a real installation or explicitly approves
adoption of an existing manual installation. A pre-install bootstrap run
must therefore remain distinguishable from an incomplete SANA installation.

State updates must be atomic (write a temporary file, validate it, then
rename). A saved completed stage is never trusted by itself: on a later run,
the installer performs a bounded health/consistency check before continuing.
A mismatch is reported and handled safely; the installer must not silently
overwrite unknown data.

The no-argument automatic installer journals host diagnostics,
system prerequisites, service account/filesystem, the isolated Python base
runtime, PostgreSQL/PostGIS engine installation, SANA role/database
provisioning, and Traccar installation/API verification. Each mutating phase
records its start and successful completion. The first three phases complete
official Stages 1, 2, and 3. Python runtime is a partial contribution to
official Stage 4, so `current_stage_number` reports 4 while
`completed_stage_numbers` omits 4 until the full official Stage 4 scope is
implemented and completed. The database-engine substage is partial Stage 5;
only successful database provisioning completes official Stage 5. Successful
Traccar installation and authenticated API checks complete Stage 6.
Historical State records that previously added 4 for `python-runtime` are
normalized on the next journaled stage write and are reported accurately by
`--status`. Handled failures, unexpected command errors, and INT/TERM
interruptions record the failed stage and a generic error code without
recording secret values. The `--status` command reports the current stage,
stage status, last successful operation, completed stages, and last error code.

Long-running Python-runtime operations (APT installation, source download,
extraction, configure, compilation, and staged installation) run in dedicated
sessions/process groups. The command is launched as a named Bash coprocess, so
Bash exposes its PID as part of coprocess creation; the signal handler can use
that PID even before the normal active-child variable assignment occurs. On
INT/TERM, the installer sends TERM to the active child process group, allows a
short grace period, escalates to KILL if needed, and waits for the supervised
command before journaling the interrupted stage.
The installer tracks the exact root-owned `mktemp` workspace created for that
Python build and removes it on handled interruption only after validating its
path, parent directory, directory type, and ownership. Ordinary command failures
continue to retain diagnostic workspaces. The final runtime is published only
by an atomic directory rename after staged installation; a signal after
publication does not delete the published runtime, which must pass verification
on the next run before reuse.

On every no-argument rerun, the installer first reconciles the complete
metadata set, reports the saved journal, and re-evaluates host prerequisites
and the selected Release Manifest. Stages 1–4 and the PostgreSQL engine
substage are rechecked through their own idempotent handlers. A completed
database-provision stage is not repeated blindly: its role login/superuser
attributes and database ownership are checked against the live PostgreSQL
catalogs. If both objects were created successfully but the process stopped
before the completion journal was written, the installer reconciles that
journal only after the same live catalog verification. Partial or inconsistent
database objects fail closed and require inspection; they are never overwritten.
A Traccar archive interrupted by a transient network failure remains in the
protected persistent download directory and resumes on a later invocation.
The installer does not claim unattended background downloading after an SSH
session ends. This recovery scope covers the automatic path through official
Stage 6; it is not a claim of full recovery for later GPS, SANA application,
Nginx, application activation, database migrations, or upgrade rollback.

## Official Stage 5 — PostgreSQL/PostGIS engine substage (partial)

The explicit `--plan-database` command performs a read-only preflight using
the selected Release Manifest. It checks the manifest's PostgreSQL major, PostGIS compatibility,
installed PostgreSQL server packages and clusters, required APT candidates,
package-manager locks, and an APT install simulation. Before consulting APT
candidates, it checks the local package-index timestamps without modifying
them. Missing indexes or indexes at least 24 hours old block planning with an
instruction to run `--refresh-package-index` and retry; planning never refreshes
indexes automatically.

For both installed PostGIS packages and candidates selected for missing
packages, the package version's major/minor series must exactly match the
Manifest's `components.postgis.version_series` (for example, `3.4`). A
mismatch or unrecognized version fails closed. The installer verifies the
installed package versions again after installation before marking this
substage complete.

`--prepare-database` repeats the preflight immediately before installation
and installs only missing manifest-pinned PostgreSQL/PostGIS packages using
`--no-install-recommends --no-upgrade --no-remove`. Any proposed package
removal or upgrade blocks the operation. Ubuntu package maintainer scripts may
initialize or start the distribution's default PostgreSQL cluster; this
side effect is reported before installation. The installer does not create,
drop, reset, or alter the SANA database or role, set passwords, change
authentication configuration, or reconfigure existing clusters in this
substage. A conflicting installed server or cluster major version fails closed.

The explicit `--plan-database-provision` command performs a read-only
preflight. It requires the Manifest-selected PostgreSQL major to have exactly
one online cluster on the configured PostgreSQL port, confirms that the local
cluster accepts connections, and checks the PostgreSQL catalogs for the target
role and database. It succeeds only when **both** `sana_user` and `sana_db`
are absent. If either one or both already exist, planning and provisioning
stop without changing either object; this initial-install command never adopts,
alters, resets, or drops pre-existing database resources.

The explicit `--prepare-database-provision` command repeats that preflight,
then asks for the PostgreSQL password twice with terminal echo disabled.
An empty password, a mismatch, or a password exceeding 1024 characters causes
the installer to clear the entered values and prompt again; it does not abort
the stage for a correctable input error. No PostgreSQL object is created until
a valid matching password has been supplied.
The password is never placed in process arguments or environment variables.
It is staged only in a root-owned 0700 workspace under `/run`, encrypted into
`/etc/sana/secrets.env.cred`, and then used from a separate 0600 SQL file in
that same transient workspace. The SQL uses a randomly generated dollar-quote
delimiter so quotes, backslashes, and SQL punctuation in the password are not
interpreted. The transient password and SQL files are removed after the
operation; interruption/error cleanup is attempted and the workspace is on
volatile `/run` storage. No plaintext credential is written to persistent
storage, logs, command arguments, shell history, or status output.

The role is created with `LOGIN SUPERUSER`; `sana_db` is created with
`sana_user` as its owner. The SQL files remain root-owned mode 0600 inside the
root-only transient workspace. Because the `postgres` operating-system user
cannot traverse that workspace, the installer does not ask `psql` to open
those file paths with `--file`. Instead, the root process opens each file and
streams its contents through a pipe to `psql` running as `postgres`; SQL text
and password material never appear in process arguments or environment
variables. CI verifies that the receiving database identity cannot read the
private file directly and that the SQL arrives intact on standard input.

This SUPERUSER grant is intentionally temporary for initial project bring-up;
revisit least-privilege separation after SANA is operational. The installer
verifies the role's login/superuser attributes and database ownership before
marking the official stage complete.
If database creation fails after the role was created, the installer
intentionally retains that role and its ownership marker rather than trying
to remove it. The role-creation SQL and marker are committed atomically. On a
later run, the installer reads the expected marker from encrypted metadata,
checks the live role comment and its LOGIN/SUPERUSER attributes, and only then
resumes creation of the missing database. If the marker or role attributes do
not match, provisioning fails closed without changing either resource. The
encrypted password and provisioning token remain available for a safe retry
and are never displayed.

The journal maps `database-engine` to official Stage 5 as a partial
contribution. It must not add 5 to completed official stages. The completed
`database-provision` phase is the marker that completes official Stage 5.
Both substages are invoked automatically by the no-argument fresh-install and
resume flow, while their explicit plan/prepare commands remain available for
controlled diagnostics and maintenance.

## Official Stage 6 — Traccar and SANA API credentials

Stage 6 reads the Traccar version, Linux x86_64 asset name, official download URL,
SHA-256 checksum, required Java major version, local API port, and bind-address
policy from the selected SANA Release manifest. It does not track the latest
upstream Traccar release independently. A new SANA Release can select a newer
compatible Traccar release without editing the installer script.

The read-only `--plan-traccar` command validates the Manifest metadata,
architecture, Java package candidate, package-index freshness, APT locks, and
any existing Traccar installation/version. The mutating `--prepare-traccar`
command installs only the missing Manifest-selected Java runtime package using
APT no-upgrade/no-remove safeguards, downloads the exact Traccar archive,
verifies SHA-256, checks the ZIP, and runs the official `traccar.run` installer.
An existing Traccar installation is inspected before any mutation. If its
installed version differs from the selected manifest version, both planning
and preparation stop safely: version upgrades and downgrades are disabled
until SANA can back up and restore Traccar's database and all external data
as one verified recovery unit. This is important because Traccar may migrate
its database schema when a newer server starts; restoring only `/opt/traccar`
would not guarantee a recoverable installation. Same-version reuse remains
supported. A failed fresh installation is removed, including its newly
created service unit.

The rollback implementation retains the prior systemd enabled and active
states for an existing-install transaction and restores those states after
restoring the files and unit. It must not enable a service that was previously
disabled, or start one that was previously inactive. This rollback path is
kept as defensive recovery logic, but it is not permission to perform a
version-changing upgrade while database/external-data recovery is unsupported.

For an existing installation, the API port is read from its existing
`traccar.xml` (`web.port`) and must agree with any configured
`TRACCAR_PORT`. For a fresh install, the Manifest default port is used;
a conflicting custom port is rejected. The entered email is normalized to
lowercase before both registration/authentication and encrypted storage.

The Traccar web interface and REST API share the same listener. The Manifest
requires `web.address=127.0.0.1`; this is a security requirement, not merely
an expected value. Traccar's documented default when `web.address` is absent
is to bind to all available interfaces. Stage 6 therefore adds the setting to
a fresh installation before its first service start. On an already-installed,
active same-version service, it creates a protected copy of the previous
`traccar.xml`, changes only the `web.address` entry (or adds it if absent),
preserves the rest of the XML, and restarts Traccar only when the value changes.
An inactive same-version service remains untouched and Stage 6 fails closed.

After the API becomes healthy, Stage 6 checks the actual listening socket with
`ss`. It requires exactly one listener on the configured API port, bound to
`127.0.0.1`, and verifies that the socket belongs to the Traccar systemd
process. The kernel-reported IPv4-mapped representation `[::ffff:127.0.0.1]`
is accepted as equivalent to `127.0.0.1`; IPv6 loopback (`[::1]`), wildcard,
other-interface, extra-listener, missing-process, or unverifiable results are
failures—not warnings. If the installer cannot prove
the listener is loopback-only, it stops Traccar rather than leave a possibly
public web/API listener running. A successful Stage 6 reports an explicit
confirmation that both the Traccar web interface and API are local-only.
No Traccar API or device-protocol firewall ports are opened or changed.

Traccar remains responsible for its own database engine, database files,
storage path, schema, and raw GPS data. Stage 6 does not create a Traccar
database or database role, migrate data, or change device protocol ports.

After the API is ready, the administrator enters a Traccar email and password
twice-hidden. Invalid email syntax, an empty/overlong/unsupported password,
or a password mismatch causes an immediate re-prompt rather than aborting
Stage 6. Traccar 6.16 exposes `newServer` in `GET /api/server`. If it is
true, the installer registers the first user with `POST /api/users` using
`name=email`, `email`, and `password`; Traccar's own `UserResource` assigns
administrator privileges to the first user automatically. If the registration
endpoint rejects the submitted user data with HTTP 400, 409, or 422, the
installer asks for corrected credentials and retries. If `newServer` is
false, the installer does not attempt public registration: it verifies the
supplied existing account instead and re-prompts after an authentication
rejection. Network failures, unhealthy API responses, malformed server data,
and other operational errors remain real Stage 6 failures and trigger the
normal fail-closed recovery path; they are not mislabeled as credential typos.

The credentials are stored only in the encrypted installer secrets file under
both the backend keys `TRACCAR_API_USERNAME` / `TRACCAR_API_PASSWORD` and the
GPS worker keys `SANA_GPS_TRACCAR_API_USERNAME` /
`SANA_GPS_TRACCAR_API_PASSWORD`. The stage verifies HTTP Basic authentication
against `/api/users`, `/api/devices`, and `/api/positions`, matching the API access method
used by SANA. The later application/service stage must inject these encrypted
values into the backend and GPS worker service credentials; they are never
written to ordinary logs or plaintext persistent configuration.

Mutating Stage 6 is blocked unless official Stage 5 database provisioning is already recorded as complete; the read-only plan remains available before that point. Successful completion is journaled as official Stage 6. The no-argument automatic installer invokes the same guarded Traccar preparation after Stage 5 succeeds, including persistent download resume, checksum verification, first-admin registration or existing-admin verification, and authenticated API checks. The explicit commands
`--plan-traccar` and `--prepare-traccar` remain available for controlled
diagnostics and maintenance.

## Logging and secrets

Every mutating run, including commands that refresh APT indexes while planning,
receives the global process lock and its own report. Read-only diagnostics and
status queries do not need the mutation lock.

Reports are stored under `/var/log/sana-installer/runs`. The directory and its
parent are root-owned with mode 0700; each report is a root-owned regular file
with mode 0600 and a unique UTC timestamp plus 128-bit random run identifier.
The same run identifier appears on every persisted event line and in the report
filename, allowing warnings and errors to be correlated to one execution. The
installer keeps the 30 most recently updated managed reports. Older managed
reports are pruned only after a new report has been created and validated. The
current report is never removed. A root-level `latest.log` symlink is updated
atomically to the current report; an existing non-managed entry is preserved.
Legacy reports outside the managed `runs` directory are left untouched.

Each persisted event line has a timestamp, run identifier, and severity
(`INFO`, `WARNING`, or `ERROR`). Warning and error messages therefore form
the per-run operational history in that report; no separate unbounded event
store is created.

On graceful process exit, the same report receives a structured run summary:
result, exit code, warning/error counts, and planned, started, completed,
verified, failed, and skipped stages. A stage already completed on an earlier
run is listed as verified only after its live state passes verification.
Read-only commands that do not create a run report do not receive this summary.
A forced kill or host power loss can prevent the exit summary from being
written; the absence of its closing marker indicates an abrupt termination.

Persistent reports contain only explicit operational messages (timestamps,
stage transitions, safe action labels, outcomes, and sanitized failure
messages). The installer does not tee or otherwise capture arbitrary
stdout/stderr from child processes, raw command diagnostics, prompts, command
arguments, configuration contents, metadata contents, or secrets. Such output
may remain visible on the terminal/standard streams but is not copied into the
persistent report. Passwords, tokens, private keys, cookies, authorization
headers, and other secret values must never be printed or stored in ordinary
logs. Error messages must not echo untrusted input or raw diagnostic output.

## Concurrency

Only one installer operation may run at a time. A process-wide lock prevents
accidental duplicate invocations and is released automatically when the
process exits.

## Backups, activation, and rollback

Before important changes, the installer automatically creates and verifies
a recoverable backup of every component being changed, including the
database when database changes are planned.

The active application plus the two previous application releases are
retained. A new release is prepared separately, with its own virtual
environment, and is activated only after migrations and health checks pass.

During an upgrade, user access remains in maintenance mode until the new
release passes health checks. If activation or health checks fail, the
installer automatically returns the application to the previous release.
If the database must also be restored, the pre-upgrade database backup is
restored as part of rollback while user access is still blocked; the installer
must first ensure no user writes occurred after maintenance mode began.
Failed release files and diagnostic logs are retained for investigation.
If rollback itself fails, the system remains in maintenance mode and reports
the recovery steps rather than reopening access.

## Safety boundaries

Routine, safe, and reversible operations are automated. Destructive,
data-losing, or irreversible operations require explicit administrator
approval. Existing application/database data is preserved by default.
The installer must never silently reset, drop, or overwrite an existing
database.

## Development boundaries

Installer implementation is staged on the dedicated installer branch and
reviewed through its pull request. Do not modify the legacy deploy/reset
scripts. Do not merge the installer pull request until all planned phases,
tests, and final review are complete.


## Interrupted child-process recovery (bootstrap implementation)

The Python runtime build supervises its long-running external commands in
separate process groups. A handled INT/TERM stops the active process group and
waits for it before marking the current stage failed. Only the exact temporary
workspace created by the current run is eligible for automatic cleanup; the
installer does not recursively clean arbitrary files under `/opt/sana` and
retains workspaces after ordinary failures for diagnosis. If the staged runtime
has already been atomically published, it is retained for diagnosis and is
reused only after version, standard-library, and pip checks pass on a later run.
CI injects SIGTERM during an actual CPython compilation, verifies that the
compiler process group is gone, verifies the interrupted workspace was removed,
and then retries the installer to completion. This remains bounded recovery
for the currently implemented bootstrap stages, not full product installation
or upgrade recovery.


## Traccar archive download recovery

The Stage 6 Traccar archive download uses a bounded retry policy for transient
network failures. Its partial archive is stored under
`/var/lib/sana-installer/downloads/`, beneath the root-protected installer
state directory, with a filename bound to the Traccar version and manifest
SHA256. The directory is mode 0700 and partial files are mode 0600. A later
installer invocation reuses only the matching manifest-specific partial file
and resumes it with HTTP byte ranges. If the release server rejects range
requests, that partial file is truncated and restarted from byte zero. A
network failure or interrupted installer process preserves the partial file
for the next invocation; it is not treated as a completed artifact and is not
extracted. This is resume-on-next-run recovery, not an unattended background
download after an SSH session ends.

Each curl attempt may run for up to 7200 seconds. A transfer below 1 KiB/s for
300 consecutive seconds is treated as stalled. Up to five outer attempts are
made for transient network failures, with exponential delays capped at 60
seconds; curl also performs its bounded internal retries. Interactive
terminals receive curl's native byte-progress display through the supervised
child's inherited terminal stderr descriptor. The installer does not ask curl
to reopen a parent `/proc/<pid>/fd` path, avoiding procfs descriptor-open
failures. Non-interactive runs retain the installer activity indicator and
log messages.

The installer must verify the complete archive against the SHA256 value in the
release manifest before moving it into the private extraction workspace,
testing it, or extracting it. A failed, incomplete, or checksum-mismatched
archive is never passed to the Traccar installer. A checksum mismatch causes
the invalid partial file to be discarded. Download retries do not relax TLS
verification or the manifest checksum requirement.


## Domain, TLS, and public-network diagnostics contract

The approved Stage 10 design is specified in `docs/installer/DOMAIN_TLS_DIAGNOSTICS.md`. That document is normative for future implementation. It requires a resumable sequence for DNS, local listeners, host firewalls, routing/NAT, external reachability, ACME issuance, and renewal. It also defines explicit administrator approval before sensitive firewall/service changes, bounded diagnose-and-retest behavior, safe continuation after unresolved web-access failures, and a complete redacted installation report.

This approval is a documentation/design decision only. It does not authorize Stage 10 code changes in the current bootstrap stabilization work. The current agreed order remains: finish the existing 0.20.37 bootstrap/Traccar fixes and CI validation, perform clean-snapshot VM acceptance and final review, then implement Stage 10 as a separate reviewed change.
