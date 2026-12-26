# SkyVault 1.1.0 - the native Android app

The first release of the **native Android app** of SkyVault.

Until now SkyVault was a web app. From this version on there is a real
Android application: a native app, written in Java on top of the framework
of Android, that talks to the **same** SkyVault backend as the browser - no
wrapper, no web view, no website in a shell.

## The packages of this release

| file | size | what it is |
|---|---|---|
| `skyvault-1.1.0.apk` | **123,638 bytes** (121 kB) | the app, signed - install it on the phone |
| `skyvault-1.1.0.aab` | **105,171 bytes** (103 kB) | the Android App Bundle, for the Play Store or for `bundletool` |

| | |
|---|---|
| version | **1.1.0** (version code 11) |
| package | `app.skyvault.android` |
| systems | Android 7.0 (API 24) and newer - tested on **Android 12 (API 31)** |
| signature | v2 + v3 (SHA-256 `f1d5f9be…5e879b122`) |
| dependencies | **none** - no AndroidX, no Kotlin, no library |

## How to install it

**On the phone**

1. download `skyvault-1.1.0.apk` with the browser of the phone
2. open the file - Android asks whether the app that downloaded it may
   install the package
3. allow it (the warning is normal for every app that is not in the Play
   Store)

**With adb**

```bash
adb install -r skyvault-1.1.0.apk
```

**The first start**

1. enter the address of your SkyVault server (`https://your-server.example.com`)
2. enter your e-mail and your password - or tap **Create an account**
3. the drive opens

## What the app does

* **the drive** - folders and files, search, rename, star, trash, delete
* **upload** - a file (or several) of the device, through the storage access
  framework: the app asks for **no permission** on the storage
* **download** - into the *Downloads* folder of the phone, through the media
  store: again **no permission** is needed
* **public links** - with an optional expiry, an optional password and an
  optional limit of downloads; revocable at any time
* **resumable** - an upload continues with the segments the server already
  has, a download continues with a range request; the phone may be switched
  off in the middle
* **pause, continue, cancel** - every transfer can be stopped at the next
  block of data
* **a notification with the progress** - the transfers run in a foreground
  service, so the system does not kill the app in the middle of a file
* **data and battery** - one transfer at a time and an optional switch that
  keeps the transfers on an unmetered network

## What was fixed on the way to this build

* **every action that patches something** — a rename, a move into a folder, a
  star, a profile change. The `HttpURLConnection` of Java knows a fixed list of
  methods and answers *"Invalid HTTP method: PATCH"*: the app now falls back to
  POST with `X-HTTP-Method-Override`, which the server turns back into the
  method that was meant (only for PATCH, PUT and DELETE, and only under
  `/api/`).
* **a transfer that the death of the app interrupted** stayed in the queue for
  ever; it is now continued at the byte it stopped at, and the right to read
  the picked file is taken as a *persistable* one, so a resumed upload can
  still read its own file after a restart of the phone.
* **an upload that failed before it began.** The file was picked, the bar of
  the transfer said *error · 0%* and nothing had left the phone: the stream of
  the picked file was built on a descriptor that the block which opened it
  closed on the way out. The descriptor now lives as long as the stream does, a
  resumed upload **jumps** to the byte it stopped at instead of reading over the
  first half of the file again, and a failed transfer says *why* on the screen.
* **the descriptor of a downloaded file was closed twice** - the same fault on
  the other side of a transfer. A stream made from the descriptor of a file uses
  the very number, so closing both returns it twice and something else loses it.
  One close now, by the object that owns it.
* **a message of the app stood over the drive**: making a public link answers
  with a dialog, and the next screen of the test could not be touched through it.
  The test closes what the app puts up, the way a person does.
* the test of the app is itself tested: a call to a helper that an edit had
  stopped defining, a dialog filled in the order a person fills it (the button
  first, the keyboard only when the button is not there), and every step says the
  screen it is looking at when it fails.
  (capitals, or a description instead of a text), scrolls a dialog whose buttons
  fall below the screen, and prints what the screen holds when it still cannot
  find one.
* the pipeline no longer loses `adb` between the steps of a job, the harness
  pushes the file of the test with the command that exists, and the download is
  proven by comparing the **bytes** that come back with the bytes that left.

## The security of the app

* the token of the account is encrypted with **AES/GCM** and a key of the
  **keystore of Android** - it is never written to the disk in clear text
* the password is used for one request and then thrown away
* the app never sees the credentials of Telegram - it only talks to the
  SkyVault server
* the backup of the app is empty - the token does not travel to another
  device
* everything but the loopback addresses has to be `https`

## How it was tested

The pipeline (`.github/workflows/android.yml`) does the following on every
change:

1. builds the APK and the AAB with the tools of the Android SDK and checks
   the signature of the package
2. runs the tests of the harness itself (`android/tools/test_harness.py`), on
   a view hierarchy modelled on the layouts of the app - before an emulator is
   ever started
3. compiles the **real** engines of the app on the JVM and runs them against a
   **real SkyVault backend**: an upload, an upload interrupted and continued, a
   download, a download interrupted and continued, and the whole drive of the
   account - the folders, the move, the rename, the star, the search, the
   tickets, the links and the trash, with the bytes of the file compared
4. starts a **real SkyVault backend** and runs the app on an **Android 12
   emulator** (API 31): it signs up, uploads a file of the device, the file is
   **removed from the phone**, downloaded again through the menu of the app and
   compared byte for byte, the search is checked in both directions, the
   transfers and the account screens are opened, the app is signed out and the
   public link is served to an anonymous visitor - every step is written into a
   screenshot
5. publishes the package with the release

That a file that was interrupted comes back complete is also checked on the
device: a transfer that the death of the app interrupted is put back into the
queue and continues at the byte it stopped at.

The sources of the test are in `android/tools/emulator_test.py`.

## The results of this build

The tag of this version is what runs the pipeline, so these are the results of
**this** package, not of an earlier one.

| job | result | what it proves |
|---|---|---|
| Build the package | **passes** | the APK (123,638 bytes) and the AAB (105,171 bytes) are built and the signature of the package is verified |
| The harness of the emulator | **passes** (76 checks) | the test that drives the app is itself tested, on a view hierarchy modelled on the layouts |
| The transfer engines against a real backend | **passes** | the same classes the app runs, compiled on the JVM, upload and download a file against a real SkyVault server - interrupted and continued, with the bytes compared |
| Android 12 emulator | **passes** | the app installed on an API 31 emulator, with a real backend, crashes=0 |

What the run on the Android 12 emulator did, step by step, each of them
written into a screenshot attached to this release:

- signed **up** through the screen of the app (the button of the account, not a
  request made behind its back) and reached the drive
- uploaded a file of the device - 3,146,962 bytes - through the system picker,
  and the server confirmed the same size
- **removed that file from the phone**, downloaded it again through the menu of
  the app, and compared the bytes: the same sha256 came back
- made a public link through the menu of the file; an anonymous visitor with no
  account and no token downloaded **the same bytes** through it, and a revoked
  link answers 404
- searched for the file and for a word that is not there, in both directions
- opened the transfers and the account, and **signed out** back to the screen of
  the sign in
- `crashes=0` in the log of the phone

The backend suite is 145 tests, the front end 22.

## The direct mode

The direct mode is the path where the bytes travel **from the account of
the user straight to the device** and the server only hands out the
*catalogue* of the file - the server never sees the bytes.

The app speaks the same protocol as the web app for it: it asks the server
for the catalogue of a file and for the state of the private channel, and it
**verifies the bytes it received against the catalogue** (the size of every
document and the SHA-256 of the whole file).

The transport of that path - the MTProto session of the Telegram account -
stays in the web client for now: a Telegram session is a credential that
gives access to the **whole** Telegram account, the web app keeps it in the
tab of the browser and never writes it to the disk, and the Android app
deliberately does not store such a credential. Until it does, a file of the
private channel is pulled through the relay of the server and checked
against the direct catalogue - exactly like the web app does when it falls
back.

## The source

Everything is in the repository: `android/` holds the app, `android/build.sh`
builds it and `android/README.md` explains how.
