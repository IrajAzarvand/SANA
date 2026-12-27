# SANA Installer — Domain, TLS, and Network Diagnostics Contract

This document defines the required behavior for the domain, public web access,
TLS certificate lifecycle, network diagnostics, and end-of-installation
reporting. It is a design contract for official Stage 10 and related
cross-stage diagnostics; it does not claim that Stage 10 is implemented.

## Goals and non-goals

The installer must help an administrator identify and, when explicitly
authorized, resolve common causes that prevent public HTTP/HTTPS access. A
failure to configure DNS or obtain a certificate must not discard successful
earlier work or prevent unrelated installation stages from completing.

The installer must distinguish facts it has verified locally from facts that
require an external network vantage point or provider control-plane access.
It must never report an external port as reachable based only on a local
listening socket, nor claim to have changed a cloud-provider firewall that it
cannot access.

This contract does not authorize broad firewall resets, disabling a firewall,
opening unrelated ports, changing SSH exposure, or silently replacing existing
web-server configuration.

## Domain input and access modes

During a fresh installation the public domain is optional.

- **No domain supplied:** use the discovered public IP as the access host,
  show the resulting URL, and continue without requesting a public CA
  certificate for the IP. Do not invent a hostname. Report that public HTTPS
  is not configured unless a separately supported IP-certificate workflow
  exists.
- **Domain supplied:** validate and normalize the hostname, retain it in
  protected installer configuration/state, and begin the domain readiness
  checks in Stage 10. Do not assume DNS is ready merely because the syntax is
  valid.
- **Multiple names or wildcard names:** support only names explicitly modeled
  by the installer configuration and certificate request. Do not silently
  add aliases or request a broader certificate than the administrator chose.

Before changing public web configuration, show the administrator the exact
hostname(s), detected public IP, intended access URL, and required inbound
ports.

## Stage 10 readiness and diagnostic sequence

Stage 10 must be implemented as resumable, journaled substeps. A failed
substep remains visibly incomplete/blocked while independent later
installation stages continue.

### 1. Hostname and DNS

For each configured hostname:

1. Validate DNS hostname syntax and reject URL schemes, paths, credentials,
   ports, control characters, and malformed labels.
2. Query authoritative/recursive DNS using available system resolvers for A
   and AAAA records; record resolver, answer, and observation time.
3. Discover the server's public IPv4/IPv6 addresses using a trustworthy
   external observation method when available. Record whether the result is
   independently verified or unavailable.
4. Compare A/AAAA answers with the server's observed public addresses. Treat
   stale, conflicting, split-horizon, missing, or unexpected records as
   distinct findings.
5. Do not treat an absent AAAA record as an error when IPv6 is not configured.
   If an AAAA record exists but points elsewhere or the host has no working
   IPv6 path, report the mismatch because clients may prefer that route.
6. Recheck DNS after administrator changes, allowing for propagation and
   resolver caching. A single negative lookup must not be described as proof
   that no authoritative record exists.

If DNS is not ready, report exactly what was observed and what must change.
Do not request a public certificate for a hostname that does not resolve to
the intended server unless a separately supported DNS-01 challenge has been
configured and verified.

### 2. Local port ownership and service binding

For TCP ports 80 and 443, inspect:

- all listening sockets, address families, local addresses, and owning
  processes/PIDs;
- whether the port is free, occupied by Nginx, occupied by another web
  server, or occupied by an unknown/unverifiable process;
- whether the owning service is active, enabled, and managed by the installer;
- whether the intended service is bound to the correct wildcard/public
  interfaces rather than loopback only;
- existing Nginx configuration, syntax validity, virtual-host conflicts, and
  configuration ownership before changing it.

A local port conflict is not the same as a remote firewall block. Do not kill
or reconfigure an unrelated process automatically. Explain the process,
service, and port conflict and request administrator direction where a
change is possible.

### 3. Host firewall inspection

Detect and inspect the active firewall implementation(s), including where
available:

- UFW status and numbered rules;
- firewalld state, zones, and services;
- nftables ruleset and relevant chains;
- iptables/ip6tables rules and policy;
- relevant persistent firewall configuration and service state.

Do not assume UFW is installed or authoritative. Detect whether multiple
firewall managers are active and report ambiguity rather than making
conflicting changes.

If a narrowly scoped rule is clearly missing, propose the exact protocol,
port, direction, and source scope. Ask for explicit administrator approval
before changing firewall policy. The default web requirement is inbound TCP
80 and 443; do not open UDP, device-protocol ports, database ports, Traccar
management ports, or unrelated services.

Before applying an approved change:

- preserve the existing ruleset and active SSH access;
- save a recoverable snapshot using the relevant firewall manager's supported
  mechanism;
- apply only the approved minimal rule;
- verify the resulting rule and firewall service state;
- perform a new connectivity test;
- roll back the specific change if verification shows that it damaged
  connectivity or did not produce the expected local firewall state, where
  rollback can be performed safely.

Never flush all rules or disable the firewall as a troubleshooting shortcut.
If the active firewall cannot be safely identified or backed up, stop before
mutating it and provide manual instructions.

### 4. Routing, NAT, and provider-level controls

When local listeners and host firewall rules appear correct but external
connectivity fails, inspect what can be observed safely:

- public IP versus interface address and likely NAT/private-address use;
- default route, relevant routes, interface state, and address-family
  availability;
- local connection to the intended listener;
- connection from the server to its own public address, noting that NAT
  loopback/hairpin behavior may make this test inconclusive;
- external TCP reachability from an independent probe, when such a probe is
  available.

Explain that provider security groups, VPS control-panel firewalls, upstream
ACLs, router port forwarding, carrier-grade NAT, ISP filtering, and
intermediate routing may be outside the installer's administrative control.
Do not label any one of these as the confirmed cause without evidence.
Where no independent external probe exists, mark external reachability as
**not verified** and provide a clear manual test instruction.

### 5. Diagnose, propose, approve, and retest

Every detected problem must be represented as a finding with:

- a stable finding identifier;
- affected hostname, address family, protocol, and port where applicable;
- observed evidence and command/tool result (with secrets redacted);
- confidence: confirmed, likely, inconclusive, or not testable;
- probable cause(s), kept distinct from confirmed facts;
- a minimal proposed remediation;
- whether the installer can safely perform it;
- whether administrator approval is required;
- post-action verification and rollback outcome.

For an action that changes firewall, service, routing, or public exposure,
present the proposed change and its impact before execution and require an
explicit affirmative answer. An answer declining the change leaves the host
unchanged and is recorded as such.

After an approved change, rerun the relevant diagnostic checks. If the test
still fails, do not repeat the same change blindly. Reassess the evidence,
identify remaining possible causes, and offer the next safe remediation.
Bound automatic retries to avoid loops.

If the problem is provider-side or otherwise outside installer control,
provide exact administrator actions for the relevant control panel/provider
without pretending to execute them.

## Certificate issuance and renewal

Let's Encrypt is the preferred default public CA, subject to its current
validation requirements and rate limits. The certificate method must be
selected based on verified reachability and administrator configuration.

- HTTP-01 requires the hostname to resolve to this server and inbound TCP/80
  to reach the ACME challenge responder.
- TLS-ALPN-01 requires inbound TCP/443 and compatible challenge handling.
- DNS-01 may be offered only when a supported DNS provider integration or a
  safe manual challenge workflow exists. Do not request or store arbitrary
  DNS-provider credentials without a separately reviewed secret-handling
  design.
- Do not silently switch challenge types when the required proof cannot be
  completed.

After issuance, verify the certificate chain, hostname/SAN coverage,
validity interval, private-key match, file permissions, and HTTPS response.
Keep private keys root-protected and out of logs, command arguments, ordinary
environment files, and reports.

Configure renewal through the supported Certbot/systemd timer or another
explicitly selected ACME client. Verify that the renewal scheduler is enabled,
run a staging/dry-run renewal test where supported, and configure a deploy
hook that reloads Nginx only after successful renewal. Verify Nginx after the
reload. Record renewal mechanism, timer/service state, last test, and next
expected check. A certificate is not considered operational merely because
issuance succeeded once.

If issuance fails, do not install a self-signed certificate and describe it as
trusted public HTTPS. Do not force HTTPS redirection until a valid certificate
and working HTTPS virtual host have passed checks. The installer may complete
other independent services and report the resulting HTTP-only exposure
clearly, including its security implications.

## Failure handling and continuation

DNS, port reachability, firewall, Nginx, and certificate checks must have
separate substep outcomes. A failure in one must not erase the successful
results of another.

If all safe diagnostics and approved remediations are exhausted:

1. Mark the relevant Stage 10 substep as blocked, deferred, or failed with a
   precise reason; do not mark Stage 10 complete.
2. Preserve configuration and diagnostic evidence needed for a retry.
3. Continue all independent remaining installation stages.
4. Do not claim HTTPS is ready, and do not silently expose a private backend,
   Traccar, PostgreSQL, or other internal service.
5. Complete the overall installation when all required non-dependent stages
   succeed, while clearly distinguishing **installation complete** from
   **public HTTPS ready**.
6. Provide the administrator with a resumable command/operation that reruns
   only domain/network/TLS work after DNS or firewall corrections. It must
   not reinstall Python, PostgreSQL, Traccar, or other already verified
   components.

If a later stage strictly depends on a working web endpoint, it must either
use a safe local-only configuration or be explicitly deferred; it must not
weaken the security boundary to force completion.

## Final installation and diagnostic report

Produce a human-readable report and a machine-readable record. The report
must cover all issues encountered during the entire installation, not only
Stage 10. For each issue include:

- timestamp and official stage/substep;
- severity and current status;
- concise description and redacted evidence;
- confirmed cause versus hypotheses;
- actions attempted, who approved them, and exact outcome;
- changes applied and rollback results;
- remaining risk or operational limitation;
- prioritized, actionable next steps and commands/manual provider actions
  where safe to provide.

Include a stage summary, services/versions and health results, public access
URL, domain/DNS observations, local and external port-check confidence,
firewall changes, certificate issuer/expiry/renewal status, deferred work,
and the path to the detailed private run log. Never include passwords,
tokens, private keys, encrypted credential payloads, or sensitive challenge
material.

The report must not imply that an unresolved issue was fixed. Distinguish
**resolved**, **partially resolved**, **unresolved**, **not verified**, and
**not applicable**. Preserve prior findings across retries and append the
new observations so the administrator can see what changed.

## Persistent state, retry, and idempotency

Store only the minimum non-secret domain/TLS configuration and diagnostic
state in the existing protected installer metadata. Keep detailed logs
root-only. Do not introduce a new database or notification subsystem merely
for installer reporting.

A retry must revalidate real host state instead of trusting old success
markers. It must be idempotent, preserve valid certificates and unrelated
Nginx/firewall configuration, and modify only resources it owns or changes
that the administrator explicitly approved. A previously blocked Stage 10
must be safely resumable without replaying completed unrelated stages.

## CI and acceptance requirements

Before Stage 10 is considered implemented, CI must cover at least:

- domain syntax, normalization, A/AAAA resolution states, mismatch and
  propagation handling;
- IPv4/IPv6 and NAT/private-address classification;
- local listener ownership, wildcard/bind checks, occupied ports, and
  unknown processes;
- UFW, firewalld, nftables, and iptables detection, including absent,
  inactive, ambiguous, and unsupported states;
- proposed firewall changes, refusal, explicit approval, minimal mutation,
  SSH preservation, verification, and rollback paths;
- distinction between local listener success and external reachability;
- unavailable external probes and provider-side firewall uncertainty;
- ACME challenge preconditions, failed issuance, valid certificate checks,
  renewal timer and dry-run behavior, deploy-hook reload, and redaction;
- continuation to later independent stages after DNS/port/ACME failure;
- final report completeness, secret redaction, persistent findings, and
  retry-only-Stage-10 idempotency.

Tests must use isolated fixtures/mocks or disposable environments. They must
not change production firewall rules, production DNS, or production services.
A green unit/static CI run does not replace a real VM test and, where needed,
an independent external connectivity test.

## Implementation boundary

This document records approved future behavior. It does not authorize
implementing Stage 10 in the same change as the current bootstrap fixes.
First stabilize and validate the already agreed bootstrap/Traccar changes
through CI and a clean VM test. Implement Stage 10 only afterward, in a
separate reviewed change.
