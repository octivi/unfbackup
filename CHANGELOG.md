# Changelog

## [2.0.1] - 2026-12-24

### Added

- Add a `.deb` package for Debian 12 and 13 and Ubuntu 24.04 and 26.04 LTS. Install it with APT,
  configure `/etc/unfbackup/unfbackup.conf` and enable the systemd timer for daily backups
  ([#3](https://github.com/octivi/unfbackup/issues/3))
  ([`6f01279`](https://github.com/octivi/unfbackup/commit/6f01279b36047aeb6b0404414f927b31b45ca041))
  (Marcin Engelmann)

## [2.0.0] - 2026-12-21

See
[Upgrading from 1.x](https://github.com/octivi/unfbackup/blob/v2.0.0/README.md#upgrading-from-1x)
for migration instructions.

### Changed

- **Breaking:** Require a Unix-like system and Python 3.11 or newer. Pin the runtime dependencies in
  `requirements.txt` and the Python Docker base image by version and digest
  ([`c5a7d76`](https://github.com/octivi/unfbackup/commit/c5a7d76bef3ed81adb0a9c1d2e18136a6451fc6f),
  [`3137fae`](https://github.com/octivi/unfbackup/commit/3137fae0ea45f5b5ad7660c868f1a00d4d8ca51c))
  (Marcin Engelmann)
- **Breaking:** Limit connection establishment to 10 seconds, login and download to 9 minutes in
  total, and logout to a separate minute. Increase the systemd startup timeout to 11 minutes
  ([`c5a7d76`](https://github.com/octivi/unfbackup/commit/c5a7d76bef3ed81adb0a9c1d2e18136a6451fc6f))
  (Marcin Engelmann)
- **Breaking:** Validate controller URLs before login and reject redirects and non-2xx API
  responses. Use the direct HTTPS address with a valid host and optional port, without credentials,
  queries or fragments
  ([`08126b2`](https://github.com/octivi/unfbackup/commit/08126b2f20781480adf9121b13831f4334a84f84),
  [`ff28229`](https://github.com/octivi/unfbackup/commit/ff28229c56168b8a98c00f7fa9e2610590dccb29))
  (Marcin Engelmann)
- **Breaking:** Reject blank or unusable backup filenames, including control characters and line
  breaks. Require a usable controller basename when selecting an automatic name
  ([`4e18867`](https://github.com/octivi/unfbackup/commit/4e18867b29560b1dcda69b157214049460df1379),
  [`11436ba`](https://github.com/octivi/unfbackup/commit/11436bafe0358652f0d34df5fa46780943e4481b))
  (Marcin Engelmann)
- **Breaking:** Require hard-link support for automatic filenames. Preserve complete backups on name
  collisions using numeric suffixes, including during concurrent runs
  ([`8d3fa1a`](https://github.com/octivi/unfbackup/commit/8d3fa1a4fbf71755b26eaedd044ec15ea3b00c01))
  (Marcin Engelmann)
- **Breaking:** Require a positive integer scheduler interval in seconds with an optional `s`, `m`,
  `h` or `d` suffix. Fail before requesting a backup if the interval is invalid
  ([`af395e2`](https://github.com/octivi/unfbackup/commit/af395e23f2f833227e6ecc0c9a9365f9a10b3fcf))
  (Marcin Engelmann)
- **Breaking:** Reject unexpected client command-line arguments with exit status 2
  ([`5d3c0f3`](https://github.com/octivi/unfbackup/commit/5d3c0f335f852dce1209107c2593d960af70abf0))
  (Marcin Engelmann)
- **Breaking:** Reject insecure TLS mode when a custom CA bundle is configured. Warn when TLS
  verification is disabled
  ([`d58fb8f`](https://github.com/octivi/unfbackup/commit/d58fb8ffd5a36995ae792ee59f1ffb3843a898df))
  (Marcin Engelmann)
- **Breaking:** Apply Compose UID/GID settings at runtime only. Adjust host backup directory
  permissions for the runtime identity and update overrides that depend on image build arguments
  ([`c689792`](https://github.com/octivi/unfbackup/commit/c689792471a1b61d783d586237adb0531937d15a),
  [`ce1222d`](https://github.com/octivi/unfbackup/commit/ce1222dc3407dc7d14575369e07924414a4cb3c8))
  (Marcin Engelmann)
- **Breaking:** Rename the release checksum files from `.sha256` to `.sha256sum`
  ([`1da07bb`](https://github.com/octivi/unfbackup/commit/1da07bbee160a6544a609b7cd5195eeed9d42421))
  (Marcin Engelmann)
- Keep installed application files root-owned and preserve the existing systemd configuration during
  upgrades
  ([`0dd8f20`](https://github.com/octivi/unfbackup/commit/0dd8f2075983764c5b3be9c7ac1664ae795b21d5))
  (Marcin Engelmann)
- Require stable release tags and a dated changelog entry before publishing, with automated tests
  and release note validation
  ([`b165f0b`](https://github.com/octivi/unfbackup/commit/b165f0b6bcea459ae42065cd6969f88566d70ccf),
  [`8f2ce4f`](https://github.com/octivi/unfbackup/commit/8f2ce4f46f00fc12985cac40f0e5a6e8130ed334),
  [`1e41a8b`](https://github.com/octivi/unfbackup/commit/1e41a8b726ef282a4b4ef61d3871c83e0056b40d),
  [`8975d13`](https://github.com/octivi/unfbackup/commit/8975d132ac5455c43f4fd901f4eed27f8c419ff7))
  (Marcin Engelmann)
- Format the README and changelog with Prettier before creating a release commit, and check
  repository formatting in CI
  ([`e253134`](https://github.com/octivi/unfbackup/commit/e253134ff7ad66fc238d4dd4a976a680251ca84a),
  [`1618a41`](https://github.com/octivi/unfbackup/commit/1618a41532e04ccaab6a0a8e00c8f5615b606f97),
  [`0d779b9`](https://github.com/octivi/unfbackup/commit/0d779b97b722d451d99006908f68e8ea35d04271))
  (Marcin Engelmann)

### Added

- Add `UNFBACKUP_PASSWORD_FILE` support, including Docker Compose secrets and systemd credentials.
  Read the password file on every backup attempt
  ([`2aa7bad`](https://github.com/octivi/unfbackup/commit/2aa7bad2b83ef3546f2168267f2a1a27b92efacc),
  [`2f65780`](https://github.com/octivi/unfbackup/commit/2f657800cd8c726a43dfb51d70ff479c152e2c33))
  (Marcin Engelmann)
- Document custom CA bundles for certificate verification using `REQUESTS_CA_BUNDLE` or
  `CURL_CA_BUNDLE`
  ([`d58fb8f`](https://github.com/octivi/unfbackup/commit/d58fb8ffd5a36995ae792ee59f1ffb3843a898df))
  (Marcin Engelmann)
- Publish tagged multi-platform Docker images to GHCR for `linux/amd64` and `linux/arm64`
  ([`8a97cad`](https://github.com/octivi/unfbackup/commit/8a97cadbbd827c7cd6454e716b4ed787ecdd7b3f))
  (Marcin Engelmann)
- Add `-h` and `--help` to display usage and required environment variables
  ([`5d3c0f3`](https://github.com/octivi/unfbackup/commit/5d3c0f335f852dce1209107c2593d960af70abf0))
  (Marcin Engelmann)
- Expand the documented UniFi OS and Network versions tested on CloudKey Gen 2
  ([`456ba80`](https://github.com/octivi/unfbackup/commit/456ba803a0994511c2ad9d575ae26ad5f5895e88))
  (Marcin Engelmann)

### Removed

- **Breaking:** End security support for 1.x. Upgrade to the latest 2.x release to receive security
  fixes
  ([`2aa27f0`](https://github.com/octivi/unfbackup/commit/2aa27f077e62c237c49a61e86c0ec0299ef844bb))
  (Marcin Engelmann)

### Fixed

- **Breaking:** Protect existing backups from invalid downloads by requiring HTTP 200 without
  Content-Range and rejecting text, XHTML and JSON media types. Request identity encoding, accept
  only identity or gzip encodings, and verify gzip integrity before publication. Reject blank
  `Filename` headers in both naming modes
  ([`98b9a7d`](https://github.com/octivi/unfbackup/commit/98b9a7df076a043dde607e5fe24dbd94e495b10f),
  [`11436ba`](https://github.com/octivi/unfbackup/commit/11436bafe0358652f0d34df5fa46780943e4481b))
  (Marcin Engelmann)
- Report missing or conflicting password sources before the scheduler enters its backup loop.
  Continue waiting the configured interval after failed backup attempts
  ([`d748116`](https://github.com/octivi/unfbackup/commit/d7481166c9f37530308943f213ad59416062966a))
  (Marcin Engelmann)
- Include the destination path in errors when saving a backup fails
  ([`74ee3d5`](https://github.com/octivi/unfbackup/commit/74ee3d5744a2e66ff9b0e11b70f13070c9ecc6a2))
  (Marcin Engelmann)

## [1.0.2] - 2026-12-08

### Fixed

- Stream backups to reduce memory use and preserve the previous copy if the download is empty or
  interrupted, or if saving the new copy fails
  ([`4cb335f`](https://github.com/octivi/unfbackup/commit/4cb335f74f740ad0b072ee4dc7c4e2dc286934f1))
  (Marcin Engelmann)
- Save backup files with owner-only permissions
  ([`4cb335f`](https://github.com/octivi/unfbackup/commit/4cb335f74f740ad0b072ee4dc7c4e2dc286934f1))
  (Marcin Engelmann)
- Confirm that the backup was saved when reporting a controller logout error
  ([`4cb335f`](https://github.com/octivi/unfbackup/commit/4cb335f74f740ad0b072ee4dc7c4e2dc286934f1))
  (Marcin Engelmann)
- Include Docker build exclusions in release archives and link to the installation instructions from
  the release notes
  ([`63e04e6`](https://github.com/octivi/unfbackup/commit/63e04e63b61b7a0046359b972f9048bb15d54f43))
  (Marcin Engelmann)

## [1.0.1] - 2026-05-14

### Changed

- Improve the README structure with a clearer quick start, configuration reference, Docker Compose
  guidance, and systemd backup directory details
  ([`5d2d19e`](https://github.com/octivi/unfbackup/commit/5d2d19ef0e2b340ba4b5b23635382c5630fe5865))
  (Marcin Engelmann)
- Align the systemd installation steps in the README and generated release notes
  ([`e677fac`](https://github.com/octivi/unfbackup/commit/e677fac4ea8509d4c85963c0e96bd5344519536d))
  (Marcin Engelmann)

## [1.0.0] - 2026-05-13

### Added

- Add a UniFi OS backup downloader that logs in to a controller, downloads the backup file, logs
  out, and stores the result in a configured destination directory
  ([`1a488b7`](https://github.com/octivi/unfbackup/commit/1a488b77f0cd2e40639d31e76f24ddec85b5dead))
  (Marcin Engelmann)
- Add environment-based configuration for controller credentials, destination directory, fixed
  destination filenames, and optional insecure TLS handling
  ([`1a488b7`](https://github.com/octivi/unfbackup/commit/1a488b77f0cd2e40639d31e76f24ddec85b5dead))
  (Marcin Engelmann)
- Add documented local Python, Docker, Docker Compose, scheduler, and systemd usage paths
  ([`1a488b7`](https://github.com/octivi/unfbackup/commit/1a488b77f0cd2e40639d31e76f24ddec85b5dead))
  (Marcin Engelmann)

[2.0.1]: https://github.com/octivi/unfbackup/releases/tag/v2.0.1
[2.0.0]: https://github.com/octivi/unfbackup/releases/tag/v2.0.0
[1.0.2]: https://github.com/octivi/unfbackup/releases/tag/v1.0.2
[1.0.1]: https://github.com/octivi/unfbackup/releases/tag/v1.0.1
[1.0.0]: https://github.com/octivi/unfbackup/releases/tag/v1.0.0
