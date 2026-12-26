# Changelog

All notable changes to this project are documented in this file. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [semantic versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.1.0] — 2026-12-26

The **native Android app**. Until now SkyVault was a web app; from this
version on there is a real application that talks to the same backend — no
web view, no website in a shell.

### Added — the app

- Native app in plain Java on top of the framework of Android, **without a
  single dependency** (no AndroidX, no Kotlin, no library): Android 7.0
  (API 24) and newer, `targetSdk` 34, an APK of 121 kB (123,638 bytes)
  and an AAB of 103 kB.
- Sign in and sign up, the drive (folders, files, search, rename, star,
  trash, delete), uploads through the storage access framework, downloads
  into *Downloads* through the media store — **no permission on the storage
  is asked for** on any system.
- Public links from the app, with an expiry, a password and a limit of
  downloads; revocable.
- The transfers run in a **foreground service** with a notification, one at a
  time, with an optional "unmetered network only" switch — the phone is not
  fought over and the battery is not drained.
- The token is encrypted with a key of the **keystore of Android** (AES/GCM)
  and never written to the disk in clear text; the password is used for one
  request and thrown away; no Telegram credential ever reaches the phone.

### Added — the build and the pipeline

- `android/build.sh` builds with the tools of the SDK directly (`aapt2`,
  `javac`, `d8`, `apksigner`) — no Gradle, nothing to resolve — and
  `--bundle` adds the Android App Bundle.
- `.github/workflows/android.yml` builds and verifies the signature of the
  package, runs the app on an **Android 12 emulator against a real backend**
  and publishes the APK, the AAB and the screenshots with the release.

### Fixed — the transfers survive an interruption

- A transfer that the death of the process interrupted was left in the store
  as *running* forever: nothing picked it up again and the queue was stuck.
  A service that has just been created has nothing in flight, so such a
  transfer is now put back into the queue and continues at the byte it
  stopped at.
- `takePersistableUriPermission` was never asked for, so the right to read a
  picked file died with the screen: a resumed upload could not read its own
  file any more after a restart. The right is now taken as a persistable one.

### Fixed — the upload that could not read its own file

The app picked the file, the transfer began and the bar of it said
*"error · 0%"* on a real device. The engine was not at fault — the same
engine uploads the same file against a real backend in the job beside it.
`AndroidSegmentSource` opened the picked file with
`resolver.openFileDescriptor(uri, "r")` **inside a `try`-with-resources
block** and returned a stream built on that descriptor: Java closes the
descriptor as the block is left, which happens in the middle of the `return`, so
every upload was handed a stream over a closed file. The descriptor is now kept
alive by the stream itself, an offset to resume from is *jumped to* with the
channel instead of read over, and a failed transfer prints the reason on the
screen instead of the word *error* alone.
- The reason turned out to be a second fault of the same kind: *"read failed:
  EBADF (Bad file descriptor)"*. A `FileInputStream` made from a descriptor does
  not duplicate it, so closing the stream **and** the descriptor hands the same
  number back twice — and whatever opened a socket in between has its socket
  closed instead. The descriptor is closed once, by the object that owns it, and
  a file read from the beginning is left to the stream of the provider, which
  owns its descriptor already. The name of the failing class is shown with the
  reason now, on the screen and in the test.
- The same two faults were waiting in the **download** into a file of the
  device: `FileTarget.streamForAppend` closed the stream made from the descriptor
  of a `RandomAccessFile` and then closed the file itself, which is the same
  number twice. It flushes and closes the file once now.

### Fixed — the test that could not see a signed-in app

The sign in of the app works and the drive is on the screen, and the harness of
the emulator still said the sign in had failed: it asked the screen for the
list of files, and an Android list with no rows has nothing to say about itself.
`DRIVE_MARKS` (the list, the words of the empty folder, the account in the bar)
and `shows_the_drive()` are now the only way the harness knows it is looking at
the drive, and the harness carries a check that builds an empty drive out of
nodes and must recognise it.

### Fixed — the word of a button, however it is written

The upload and the download passed on a real emulator and the public link did
not: the test tapped *Share link*, waited for a button that reads **Create** and
reported that no dialog had appeared. The theme of a device writes the word of a
button in capitals, and a button can also say itself in its description instead
of its text. `labelled()` compares a word without regard to case in either, and
refuses a node that is not on the screen; a dialog whose buttons fall below the
screen is scrolled and asked again; a failure prints what the screen does hold.

### Fixed — the message that stood over the drive

The link worked: the button of it was found, the server had it, an anonymous
visitor downloaded the same bytes and a revoked link answered 404. The next step
of the test could not see the drive, because **the app was still talking**: the
answer to making a link is a modal dialog — "the link is ready" — and a screen
behind a dialog cannot be touched through it. `clear_the_screens()` closes what
the app put up and waits for the drive to be reachable before the test goes on,
which is also what a person does.

- **The reason of a failure could not be read.** The runner cuts an annotation
  short, and python writes what it prints in blocks when its output is a pipe:
  the line that said what failed was not even among the last forty lines that
  were turned into an annotation. The harness now runs unbuffered and the words
  of the failure are put in an annotation of their own, before the tail of the
  log.

### Fixed — the driver was calling a method that had stopped existing

An edit that meant to put a helper *before* `where()` replaced the line that
defined it and left the body hanging after a `return`, with no name in front of
it. Python compiles that without a word; six places in the driver still called
`self.where()`, and every one of them is a path that explains a failure — the
harness would have broken at the moment it was needed most. The definition is
back, and two checks in the harness read the driver and refuse the file if any
`self.<name>(` names something undefined or a body is left without a definition.

The dialog of the search is filled the way a person fills it: the button is
looked for *before* the keyboard is fought, because the back key closes a
keyboard and closes the whole dialog when there is no keyboard to close — and a
dialog that is gone is opened again instead of failing the run.

### Fixed — every PATCH the app sends

`HttpURLConnection` of Java carries a **fixed list** of methods and answers
with *"Invalid HTTP method: PATCH"* for anything outside it. The app renames,
moves, stars and changes the profile with PATCH — so on any system whose
connection refuses the verb, every one of those actions died before it reached
the network. The client now falls back to POST with
`X-HTTP-Method-Override`, and the server turns that back into the method that
was meant — for the three verbs the API really exposes, and only under
`/api/`, so a request cannot be turned into something the server would not
have routed on its own.

* 7 new backend tests (`backend/tests/test_method_override.py`): the tunnel
  reaches the route it names, it is case-insensitive, a request without the
  header behaves as before, a method the API does not have is not invented
  (`405`), `TRACE` is not tunnelled, a delete can be tunnelled, and the
  ownership rule still answers `404` for a foreign file. **145 backend tests
  pass.**

### Fixed — the test of the app on a real screen

The emulator job had never run past `adb`, so nothing of what it does had been
executed. It was wrong in five places, and each of them made the test believe
something that had not happened:

- the file of the test was pushed with `adb shell push`, which is not a
  command of the device — the file never reached the phone;
- the source file sat in the very folder where the download has to appear, so
  the download was "verified" without any download;
- the menu of a file was opened by tapping its name, which **opens** the file
  instead of showing its actions;
- the fields were tapped at the coordinates of a dump taken *before* the
  keyboard opened. The keyboard resizes the screen and takes the button of the
  account off it: the words went into empty space and the test signed in with
  an empty account;
- the test asked the backend for `10.0.2.2` — the address the **emulator** uses
  for the computer it runs on — while the test itself runs on that computer,
  where it is `127.0.0.1`: every check ended in "urlopen error timed out".

A field is now looked up again before every touch, emptied, filled and **read
back**; the keyboard is closed before the screen is trusted; the two addresses
are two arguments; and a screenshot is checked for being a picture before it is
kept, because the pictures are assets of the release.

### Fixed — the pipeline of the emulator

- `adb` is not on the path of a GitHub runner step, so the harness died with
  *No such file or directory: 'adb'* while the emulator was already booted.
  The tools are published to every step of the job and the harness now looks
  for `adb` in `$ADB`, in the path and in the `platform-tools` of the SDK.
- The emulator job gets a limit of 45 minutes (one run held a runner for an
  hour) and a failing test writes the crash log and the screen into the
  annotations, so a red run can be read without the log of the runner.
- The release job could not have run: it is created when the tag has no
  release, it refuses to publish without an APK, and the screenshots travel as
  one archive.

### Tested — the run of this version

On the Android 12 emulator (API 31), against a real backend, with the app
installed as an ordinary person installs it: signed up **through the screen of
the app**, uploaded 3,146,962 bytes through the system picker, removed the file
from the phone and downloaded it back through the menu with the bytes compared,
made a public link through the menu and served the same bytes to an anonymous
visitor, revoked it and got 404, searched in both directions, opened the
transfers and the account, signed out, `crashes=0`. The package is 123,638 bytes
(the bundle 105,171) and its signature is verified in the same run.

### Tested

- The harness has its own tests (`android/tools/test_harness.py`, 76 checks)
  on a view hierarchy modelled on the layouts of the app, and it runs before
  the emulator is started.
- The proof on the emulator now checks a **real round trip**: the file is
  removed from the phone after the upload and the download has to bring the
  same bytes back (SHA-256), the search is checked in both directions, and
  the sign out has to return the app to the screen of the sign in.
- The engines of the app are run on the JVM against a real backend, and the
  drive itself (folders, move, rename, star, search, tickets, links, trash)
  is now part of that proof.

---

## [1.0.0] — 2026-12-26

The first release. SkyVault turns a private Telegram channel into a
multi-user cloud drive with a Drive-class web experience — and, in the
direct mode, without moving a single file byte through the server.

### Added — the direct path (device ↔ Telegram)

- **Direct download**: the server hands out catalogue data only (which
  document lives in which message of the private channel of the caller) and
  the device pulls the bytes out of Telegram itself.
  *Measured: **217–221 bytes** of server traffic instead of the full file
  (33,554,432 B → 219 B for a 32 MiB file — 99.9999 % less, a factor of
  153,000).*
- **Resumable direct downloads**: the bytes land in the origin private file
  system of the browser (disk backed, survives a reload and a restart), every
  document has a fixed offset in the file and a progress record with a
  fingerprint of the plan remembers what has already arrived. A plan that
  changed in the meantime invalidates the record, so stale bytes are never
  written into a file.
- **Integrity**: the catalogue carries the SHA-256 of the file, the device
  verifies the bytes it received and a truncated transfer is never mistaken
  for a complete one (the byte counters are compared with the announced
  size of every document).
- **Fallback**: every failure (no session, expired session, a missing
  document, a browser without the needed APIs) falls back to the relayed
  download automatically.

### Added — the traffic meter

- `GET /api/admin/traffic` reports how many bytes the server really moved,
  grouped by the public route — the number that decides the running cost.
- `POST /api/admin/traffic/reset` starts a new measurement.
- `scripts/benchmark_traffic.py` compares the relayed and the direct path
  with the same file and prints the difference.

### Added — the direct upload

- The user connects **their own** Telegram account (the server brokers the
  login, the API credentials never leave it) and gets **its own private
  channel**; the device posts the documents into that channel over MTProto
  (WebSocket transport) and the server only registers the finished
  documents.
- `POST /api/uploads/direct/commit` verifies every document — it has to
  exist in the private channel of the caller and has to have the announced
  size — before the file becomes visible.

### Added — the app itself

- Multi-user web app with folders, drag & drop (including whole folders),
  live progress, pause/resume, favourites, trash with restore, search,
  type filters, grid/list, dark mode, previews for images/video/audio/PDF
  and text, and a PWA install.
- Sign-in: email/password (argon2id), Google (OIDC, JWKS verified) and
  Telegram Login (HMAC verified) — each one optional.
- Sharing: public links with an optional password, an expiry and a
  download limit; revocable at any time.
- Quotas per account, an admin panel, an audit log and a disaster recovery
  that rebuilds the whole database from the captions of the channel.
- Streamed, resumable uploads (segments with checksums) and range-aware
  parallel downloads.

### Added — the proofs and the measurements

- `scripts/verify_direct_upload.ts` and `scripts/verify_direct_download.ts`
  prove the complete direct path against the **real** Telegram account in
  the deploy workflow.
- `scripts/verify_deployment.py` — 41 end-to-end checks against a running
  container.
- `scripts/load_test.py` — a concurrency ramp: **~250 req/s** with **0
  errors** at a concurrency of 1…80, a flat RSS of ~160 MiB and a p50 of
  3.7 ms at a concurrency of 1.
- `docs/BENCHMARKS.md`, `docs/PROVIDERS.md` — the measured numbers and the
  honest comparison of the hosting, storage and database options.

### Fixed

- The direct download lost every document after the first one: the telegram
  library closes its writer target after **each document**, not after the
  file. The sink now distinguishes `close()` (one document is done) from
  `finish()` (the file is complete) and counts the bytes it received.
- The traffic meter reported the inner route (`/files`) instead of the
  public one (`/api/files`).
- The Content-Security-Policy blocked the WebSockets of the direct mode —
  the browser could not talk to Telegram at all.
- The Telegram login broker had no rate limit.
- The Telegram session of the user was kept in `localStorage`; it now lives
  in the `sessionStorage` of the tab unless the user asks the device to
  remember it.

### Security

- argon2id password hashing, HS256 JWT with a 7-day expiry, per-IP and
  per-user sliding-window rate limits, a login lockout.
- Single-use, short-lived download tickets for native browser streaming.
- Ownership checks on every file, folder, share and upload session; a
  foreign object is answered with 404, not 403, so nothing leaks.
- Uploaded HTML/SVG/executable content is downgraded to an inert media type
  when it is served inline (stored-XSS neutralization).
- Share links are stored as hashes and support a password, an expiry and a
  download cap.
- The deployment payload that is transferred to a host is encrypted with
  RSA-OAEP for the public key of the host — the repository only ever
  contains ciphertext.

### Known limits

- In the relay mode the backend sits in the data path (the MTProto auth key
  of the storage account must never reach a browser). The backend is a pure
  stream: no temporary files, a few megabytes of RAM.
- The single process saturates at ~250 req/s; scaling beyond that means
  more processes and a database server.
- Telegram rate-limits the creation of messages (FloodWait) — the uploader
  waits and retries instead of failing.
- Telegram publishes no storage quota. "Unlimited" is Telegram's own
  wording and their terms can change without notice.
- The direct mode verifies the SHA-256 up to 256 MiB; above that the
  pure-JS hash in the browser is too slow (44 MiB/s).
