# Changelog

## [0.11.1](https://github.com/Constantin-Hentgen/Dora/compare/v0.11.0...v0.11.1) (2026-12-08)


### Bug Fixes

* drop loops that leave and come back by the same way ([#94](https://github.com/Constantin-Hentgen/Dora/issues/94)) ([8692603](https://github.com/Constantin-Hentgen/Dora/commit/8692603f8985fd707298c53a84ac58e4ac9caa89))

## [0.11.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.10.0...v0.11.0) (2026-12-08)


### Features

* dora-segments --serve, a long-running mode with a healthcheck and periodic refresh ([#91](https://github.com/Constantin-Hentgen/Dora/issues/91)) ([f4af910](https://github.com/Constantin-Hentgen/Dora/commit/f4af9105201fb6413863d8cb7993a1cb23febc44))

## [0.10.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.9.0...v0.10.0) (2026-12-06)


### Features

* grocery kind for pass_by ([#83](https://github.com/Constantin-Hentgen/Dora/issues/83)) ([d658780](https://github.com/Constantin-Hentgen/Dora/commit/d658780df2994874ae5630c21ab52139a7df941e))
* local index of places (dora-places) for pass_by ([#86](https://github.com/Constantin-Hentgen/Dora/issues/86)) ([e789c8c](https://github.com/Constantin-Hentgen/Dora/commit/e789c8cbdb458f7a9bc5a47ea525ae2acbe2522b))

## [0.9.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.8.1...v0.9.0) (2026-11-22)


### Features

* 12 bearings and a steadier score when a climb target is asked ([#79](https://github.com/Constantin-Hentgen/Dora/issues/79)) ([1c133a9](https://github.com/Constantin-Hentgen/Dora/commit/1c133a96aa50122a61309dd4f37253e25bd84fa9))

## [0.8.1](https://github.com/Constantin-Hentgen/Dora/compare/v0.8.0...v0.8.1) (2026-11-22)


### Bug Fixes

* widen the distance band to 25 % when a climb target is asked ([#75](https://github.com/Constantin-Hentgen/Dora/issues/75)) ([4598c83](https://github.com/Constantin-Hentgen/Dora/commit/4598c839047d13c9c7935195e65c3f988f601832))

## [0.8.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.7.0...v0.8.0) (2026-11-22)


### Features

* point-to-point routes, with a finish different from the start ([#69](https://github.com/Constantin-Hentgen/Dora/issues/69)) ([ab30f0c](https://github.com/Constantin-Hentgen/Dora/commit/ab30f0cccac9cf811edd9094980d33ca8472eb53))

## [0.7.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.6.0...v0.7.0) (2026-11-17)


### Features

* climb target, rank loops by wanted ascent ([#60](https://github.com/Constantin-Hentgen/Dora/issues/60)) ([39f334f](https://github.com/Constantin-Hentgen/Dora/commit/39f334fccce446a00c30c29c326b24189604191e))
* pass by a kind of place (viewpoint, clearing, restaurant…), best effort ([#65](https://github.com/Constantin-Hentgen/Dora/issues/65)) ([20ae360](https://github.com/Constantin-Hentgen/Dora/commit/20ae360b3ca1940c8e245ce87a0b02c93376b5be))

## [0.6.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.5.0...v0.6.0) (2026-11-17)


### ⚠ BREAKING CHANGES

* Dora is by-foot only (running, hiking, walking); drop speed_kmh ([#50](https://github.com/Constantin-Hentgen/Dora/issues/50))

### Features

* hiking and walking activity with the hiking-trails profile ([#54](https://github.com/Constantin-Hentgen/Dora/issues/54)) ([7b660a0](https://github.com/Constantin-Hentgen/Dora/commit/7b660a0d42c6d28daabbe3a9890246da053ceb7f))


### Miscellaneous

* Dora is by-foot only (running, hiking, walking); drop speed_kmh ([#50](https://github.com/Constantin-Hentgen/Dora/issues/50)) ([46cfa1a](https://github.com/Constantin-Hentgen/Dora/commit/46cfa1a0491afab436df37a382c9780535c247d7)), closes [#49](https://github.com/Constantin-Hentgen/Dora/issues/49)

## [0.5.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.4.0...v0.5.0) (2026-11-16)


### Features

* BRouter image with Dora's profiles, usable from another project's stack ([#44](https://github.com/Constantin-Hentgen/Dora/issues/44)) ([ddbab4a](https://github.com/Constantin-Hentgen/Dora/commit/ddbab4a9dfd4362833d67b1f236dd221e735416d))

## [0.4.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.3.0...v0.4.0) (2026-11-16)


### Features

* running-deserted profile, fewer cars, crowds and crossings ([#40](https://github.com/Constantin-Hentgen/Dora/issues/40)) ([8ca5a8e](https://github.com/Constantin-Hentgen/Dora/commit/8ca5a8ed24833f83192a18ac03faa013135f548d))

## [0.3.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.2.0...v0.3.0) (2026-11-16)


### Features

* HTTP API v1 and typed client ([#32](https://github.com/Constantin-Hentgen/Dora/issues/32)) ([5505982](https://github.com/Constantin-Hentgen/Dora/commit/5505982d678b829e7dd220c06f824c16db25f70c))

## [0.2.0](https://github.com/Constantin-Hentgen/Dora/compare/v0.1.0...v0.2.0) (2026-11-15)


### Features

* loop generator ported from Bob as a library (running) ([dbd0f92](https://github.com/Constantin-Hentgen/Dora/commit/dbd0f92990e012a29800a4e07d67a73402c89def))


### Bug Fixes

* **ops:** BRouter image that reads current segment files ([a729b9a](https://github.com/Constantin-Hentgen/Dora/commit/a729b9a1b2d407262383cac5baa84df1e799c19e))

## 0.1.0 (2026-11-15)


### Features

* project scaffold with BRouter docker-compose and segment downloader ([cccddf6](https://github.com/Constantin-Hentgen/Dora/commit/cccddf6893719987e07aa33ff6836a4f9acd5d51))
