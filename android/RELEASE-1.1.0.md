# SkyVault 1.1.0 - the native Android app

The first release of the **native Android app** of SkyVault.

Until now SkyVault was a web app. From this version on there is a real
Android application: a native app, written in Java on top of the framework
of Android, that talks to the **same** SkyVault backend as the browser - no
wrapper, no web view, no website in a shell.

## The packages of this release

| file | size | what it is |
|---|---|---|
| `skyvault-1.1.0.apk` | ~120 kB | the app, signed - install it on the phone |
| `skyvault-1.1.0.aab` | ~120 kB | the Android App Bundle, for the Play Store or for `bundletool` |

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
2. starts a **real SkyVault backend** and runs the app on an **Android 12
   emulator**: it signs up, uploads a file of the device, downloads a file
   of the drive back into the phone and creates a public link - every step
   is written into a screenshot
3. publishes the package with the release

The sources of the test are in `android/tools/emulator_test.py`.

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
