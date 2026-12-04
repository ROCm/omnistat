---
description: ROCm Omnistat release notes
keywords: Omnistat, ROCm, release notes, AMD
---

# ROCm Omnistat 1.16.0 release notes

These release notes describe notable changes since the previous ROCm Omnistat release. For information on earlier versions of ROCm Omnistat, see [Releases](https://github.com/ROCm/omnistat/releases).   

## Release highlights

This release introduces optional RCCL communication tracing with accompanying Grafana job
dashboard panels, expands network collector capabilities with direct driver-level port counter
reading, and adds site-specific documentation and runtime configuration for the Lux HPC site.

## Added

* Optional RCCL communication tracing with accompanying job dashboard panels.
* Network collector option to read port counters directly from the driver on NICs where
  sysfs totals are unreliable.
* Documentation page and companion runtime configuration for the Lux HPC site.
* Citation information for the project.

## Changed

* Updated production wheel staging workflow.
* Expanded security scanning, workflow token scoping, and automated dependency updates.

## Resolved issues

* Fixed stale extension build paths and lingering references to the removed `query`
  install extra.
* Adapted collector tests to amd-smi-only hardware environments.
* Fixed `allowed_ips` in user mode to support multiple IP addresses.
* Fixed a `NameError` in the user-mode VictoriaMetrics flush warning and replaced a
  deprecated `Event.isSet()` call removed in Python 3.13.
* Fixed non-functional documentation search field with the ROCm documentation theme.
* Capped the third-party `reportlab` dependency below 5.1 on Python 3.9, as the upstream
  5.1 release requires Python 3.10.
