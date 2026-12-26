# SkyVault for Android

The native app of **SkyVault** - a real Android application, not a wrapper around the web page.

* version **1.1.0** (version code 11)
* package `app.skyvault.android`
* Android **7.0 (API 24)** and newer - tested on **Android 12 (API 31)**
* written in plain Java on top of the framework of Android, **without a single dependency**

---

## Installation

The packages are attached to the release of the version:

| file | what it is |
|---|---|
| `skyvault-1.1.0.apk` | the app, signed - install it on the phone |
| `skyvault-1.1.0.aab` | the Android App Bundle, for the Play Store or for `bundletool` |

**On the phone**

1. download the `skyvault-1.1.0.apk` with the browser of the phone
2. open it - Android asks whether the app that downloaded it may install the package
3. allow it (the warning is normal for every app that is not in the Play Store)

**With adb**

```bash
adb install -r skyvault-1.1.0.apk
```

**The first start**

1. enter the address of your SkyVault server (`https://your-server.example.com`)
2. enter your e-mail and your password - or tap **Create an account** to make a new one
3. the drive opens: the folders and the files of the account

---

## What the app does

* **Drive** - browse the folders and the files, search, rename, star, move to the trash, delete
* **Upload** - pick a file (or several) with the system picker; the app asks for **no permission**
  on the storage, it only gets the file the user picked
* **Download** - the file lands in the *Downloads* folder of the phone and is visible in every
  file manager; again **no permission** is needed (the scoped storage of Android does the work)
* **Public links** - a link with an optional expiry, an optional password and an optional limit of
  downloads; the link can be revoked at any time
* **Resumable transfers** - an upload continues with the segments that the server already has, a
  download continues with a range request; the phone can be switched off in the middle
* **Pause, continue, cancel** - every transfer can be stopped at the next block of data
* **Notifications** - the transfer runs in a foreground service, so the progress is visible and
  the system does not kill the app in the middle of a file
* **Data and battery** - one transfer at a time (the radio of the phone is not fought over) and a
  switch that keeps the transfers on an unmetered network

## How it is built

```
android/
├── app/src/main/java/app/skyvault/android/
│   ├── App.java                  the application object: store, client, API
│   ├── MainActivity.java         the launcher - it decides where the user goes
│   ├── model/                    the files, folders, users, links and the direct catalogue
│   ├── net/                      the HTTP client, the typed API, the switch of a transfer
│   ├── security/SecureStore.java the token, encrypted with the keystore of Android
│   ├── transfer/                 the engines, the queue, the foreground service
│   ├── ui/                       the screens
│   └── util/                     the JSON parser and the formatting
├── build.sh                      the build (aapt2 -> javac -> d8 -> apksigner)
├── release/                      the key that signs the package
└── tools/                        the icons, the key and the test on the emulator
```

### The build

The app has no dependency, so there is nothing to resolve - the build uses the tools of the
Android SDK directly:

```bash
export ANDROID_SDK_ROOT=/path/to/android-sdk
export JAVA_HOME=/path/to/jdk-17
android/build.sh              # -> android/dist/skyvault-1.1.0.apk
android/build.sh --bundle     # -> and the Android App Bundle
```

The steps are:

1. `aapt2 compile` / `aapt2 link` - the resources and the manifest
2. `javac` - the sources (against `android.jar`, so that a class that does not exist on the
   phone is caught while building)
3. `d8` - the dex file
4. `zipalign` and `apksigner` - the package

> The lambdas of the sources need `java.lang.invoke.LambdaMetafactory`, which is in the runtime
> of Android but not in the public SDK. `android/tools/make_lambda_stub.py` takes the class out
> of the JDK that does the build and packs it into a small jar that is only used while the app is
> built - it never ends up in the package.

### The test

`android/tools/emulator_test.py` drives the app on an emulator: it installs the package, signs
up, uploads a file of the device, downloads a file of the drive back into the phone, creates a
public link and writes a screenshot of every step. The elements are found with the dump of the
view hierarchy of Android, so the test does not depend on the pixels of the screen.

```bash
python3 android/tools/emulator_test.py \
    --apk android/dist/skyvault-1.1.0.apk \
    --server http://10.0.2.2:8000 \
    --out android/build/screenshots
```

The pipeline (`.github/workflows/android.yml`) does exactly that on an **Android 12** emulator
against a **real SkyVault backend**.

---

## The security of the app

* **The token is encrypted.** It is a bearer credential - whoever has it *is* the account. It is
  encrypted with AES/GCM and a key that the **keystore of Android** keeps (hardware backed where
  the device has a secure element) and it is never written to the disk in clear text.
* **The password is not kept.** It is used for one request and then thrown away.
* **No Telegram credentials on the phone.** The app never sees the API id, the API hash or the
  session of the Telegram account - it only talks to the SkyVault server. The private session of
  Telegram stays in the browser, in the tab, where the web app keeps it.
* **No permission on the storage.** The upload reads the file the user picked (storage access
  framework), the download writes into the media store. The app asks for no permission on the
  files of the phone.
* **No clear text.** Everything but the loopback addresses has to be `https`.
* **The backups are empty.** The token is excluded from the backup of the app, so it does not
  travel to another device.

### The direct mode

The direct mode of SkyVault is the path where the bytes travel **from the account of the user
straight to the device** and the server only hands out the *catalogue* of the file (which
document lives in which message of which channel) - the server never sees the bytes.

The app speaks the same protocol as the web app for it: it asks the server for the catalogue of a
file (`/api/uploads/direct/download/{file_id}`) and for the state of the private channel
(`/api/uploads/direct/channel`), and it **verifies the bytes it received against the catalogue**
(the size of every document and the SHA-256 of the whole file).

The transport of the direct path - the MTProto session of the Telegram account - stays in the web
client for now. A Telegram session is a credential that gives access to the **whole** Telegram
account, and the web app keeps it in the tab of the browser and never writes it to the disk. The
Android app deliberately does not store such a credential: until it does, a file that lives in
the private channel is pulled through the relay of the server, and the app checks it against the
direct catalogue exactly like the web app does when it falls back.

---

## The key of the release

`android/release/skyvault-release.jks` signs every package of the app - the phone only accepts an
update when it carries the same signature. The key is part of the repository, so that the
pipeline and anybody else can build the **same** signed package. The app is distributed outside
the Play Store; a deployment that needs a private key should replace the key with
`android/tools/make_release_key.sh`.

| | |
|---|---|
| alias | `skyvault` |
| store password | `skyvault-release-2024` |
| SHA-256 of the certificate | `f1d5f9bed0a745111d72481690789c5164f41e7b5f83466551ed11f5e879b122` |
