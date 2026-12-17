---
name: maapetit-memory
description: Verify the optional PetitRadar connection, handbook sync and home market or indoor shop previews in MaaPetit on Windows.
---

# MaaPetit and the optional local service

The desktop application runs with ordinary user rights. A clean checkout and both MaaPetit archives must work independently of any local service. Never copy a radar package, client resources extracted from a game, or an installation manifest into this repository.

- Use PowerShell 7.4+ for development. Run `./scripts/memory-doctor.ps1 -Regression` from the project root. With no compatible installation, verify standard mode, manual handbook progress and the recipe ingredient planner.
- Build the desktop with `./scripts/build-memory.ps1`. Exit the development memory edition before replacing its executable. Keep other executables intact. The build is independent of the service.
- Install PetitRadar separately with `install.cmd --home <absolute-local-directory>`. Discovery uses Settings → General, then `PETITRADAR_HOME`, then `PetitRadar` beside the executable, then the sibling `../PetitRadar.Runtime`, then `%LOCALAPPDATA%\PetitRadar`. Explicit paths take precedence even if unavailable. Select the directory containing `current.json`. Installation checks do not read the game.
- With permission to read a running client, use `./scripts/memory-doctor.ps1 -Live -Samples 30` to time end-to-end requests. Use `scripts/memory-radar-benchmark.py` for concurrent local subscribers. Never run movement, capture or publishing tasks as part of a read-only test.
- Verify the four handbooks from a single sync. In 聚合站 → 本星发布中心, verify identity, the current UTC+8 price window, daily shop selection and sold-out exclusions. Shop stock resets at 06:00, prices at 12:00 and 20:00. Unsupported crops remain preview-only.
- Use only the service's current verified local price list. Any conflicting or unavailable evidence leaves the market unverified. Never infer ownership from player count, buildings, terrain, prices or the order of records.
- Stop at preview. Use local test doubles for mutations. Keep account data, scene references, exports and diagnostics private. Report only aggregate counts and timings.
