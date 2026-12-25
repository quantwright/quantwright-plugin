# Security policy

## Reporting a vulnerability
Email support@quantwright.com with "Security" in the subject line (the address the app uses for support and withdrawals), or follow the steps on https://quantwright.com/security. Please include what you found, the version (`qwk --version`), and steps to reproduce. Do not include real account data, keys or TradingView output.

## What happens next
1. **Acknowledge:** we confirm receipt.
2. **Triage:** we reproduce it and rate it.
3. **Fix:** we ship a fixed release.
4. **Advisory:** a dated advisory is added to this repository.

Each report's dates and actions are kept in a private log so the timeline can be shown later.

## Scope
This repository: the plugin, `qwk` and the test vectors. The hosted service is reported through the same page.

## Releases and SBOM
Each release carries a CycloneDX SBOM of the runtime dependencies, covered by the same attestation as the wheel. An attestation shows where a build came from (`built from <repo>@<sha>`). It does not show that the software is safe.

## Supported versions
The latest release only.

## Actively exploited vulnerabilities and severe incidents
If a vulnerability in this repository is being actively exploited, or a severe incident affects its security, we report it under the EU Cyber Resilience Act (Article 14): an early warning to NCSC-FI and ENISA within 24 hours, a notification within 72 hours, and a final report within 14 days after a fix is available (for an incident, within one month of the notification). We also tell affected users. The steps are on https://quantwright.com/security.
