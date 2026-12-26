# Antimatter for Anomalous

Copyright (C) 2008–2026 Execute Software. All rights reserved.

Antimatter Next is distributed under the [MIT license](license). Its
renderer, Lambda cards and application icon derive from the public
[Antimatter project](https://github.com/exec-software/exec-antimatter).
This repository contains the port to Matrix and Ny.

The development tooling is based on the
[Execute starter](https://github.com/exec-software/exec/tree/1ed2adb1c21b08cadb926c6952a52a10a41f5294).
The project builds Djinn locally and adds SDK detection, application
build targets and checks for reviewed test fixtures.

The scoped settings library comes from
[Anomalous Dimension](https://github.com/exec-software/exec-anomalous-dimension).
See the [integration notes](docs/dimension.md) for its source and checksum.

The [fonts](renderer/src/assets/fonts/) retain their original license
files. The [Particle](particle/) sources and [vendor documents](vendor/)
carry their respective notices. The Linux packager collects license
texts for installed renderer dependencies and any selected runtimes.
Optional engines, models, game data and the NIL SDK are separate inputs.
