# IGR Field: Android app for revenue field agents

An offline-first app for agents in markets, motor parks and streets. It lets them:

- **Register traders** and **map assets** (shops, stalls, properties, vehicles, signage) with GPS
- **Issue tickets and bills** for any revenue item, including daily tickets
- **Check receipts** by scanning their QR code. This works with **no network**: the app verifies
  the platform's Ed25519 signature with a public key cached on the phone.
- **Work all day offline.** Everything is queued on the phone and uploads automatically whenever
  there is signal. Sending twice is always safe.

There is no way to record cash in the app. Traders pay by bank, USSD, transfer or POS, quoting
their payer number or bill reference, and the server sends them an SMS receipt.

## Structure

| Module | What | Needs Android SDK |
|---|---|---|
| `core/` | API client, offline event rules, sync engine, offline receipt verifier, validation. Plain Kotlin, fully unit-tested. | No |
| `app/` | Jetpack Compose UI, Room database (the queue), WorkManager background sync, CameraX + ML Kit QR scanning, encrypted session storage | Yes |

## Build

You need JDK 17+ and the Android SDK (compile SDK 36). Android Studio installs the SDK for you.

```bash
./gradlew :app:assembleDebug
```

The debug build talks to `http://10.0.2.2:8000/`, which is the host machine as seen from the
Android emulator. Run the platform server there with `uvicorn app.main:app --host 0.0.0.0`. For a
phone on the same Wi-Fi network, use your computer's LAN address:

```bash
./gradlew :app:assembleDebug -Pigr.debugServerUrl=http://192.168.1.20:8000/
```

Release builds require an HTTPS server address:

```bash
./gradlew :app:assembleRelease -Pigr.serverUrl=https://revenue.yourlga.gov.ng/
```

Core tests run anywhere, with no Android SDK:

```bash
./gradlew -Pigr.coreOnly :core:test
```

## Setting up an agent

1. In the web portal, create the agent's account with the **field_agent** role.
2. Install the app on the phone and open it. The sign-in screen shows the phone's **device code**,
   for example `DEV-K7Q2-M9XA`.
3. A supervisor opens **Field devices** in the portal and registers that code to the agent.
4. The agent signs in once with network. The app downloads revenue items, rates, locations and
   the receipt key. From then on it works offline.

If a phone is lost or stolen, a supervisor clicks **Deactivate** in Field devices. The phone can
no longer upload, and the agent is signed out everywhere.

## How offline work stays correct

- Every capture gets a UUID on the phone. The server applies each one **exactly once**, however
  many times it's sent.
- A ticket can be issued to a trader registered a minute earlier and not yet uploaded. Uploads go
  oldest first, so the registration always arrives before the ticket.
- If the office rejects a registration (for example a duplicate Tax ID), tickets that depend on it
  are marked "Not accepted" with the reason, instead of retrying forever.
- An expired login, no network or an unregistered phone stop the upload and keep everything
  waiting. Nothing is lost.
- If one agent's captures are still waiting, a **different agent cannot sign in** on that phone.
  Otherwise their work would be credited to the wrong person.
- Offline, a receipt check proves the receipt is genuine but can't know whether the payment was
  later reversed. The server re-checks every inspection on upload, and the result appears under
  **My work**.

## Privacy and security (NDPA)

- **Data kept on the phone:** names, phone numbers and assets the agent captured or looked up.
  Uploaded work is purged after 7 days, and payers and assets after 30 days of no use.
- **Protection:** no cloud backup or device-transfer copies. Screenshots and recent-app previews
  are blocked. The login token is encrypted with a key held in the Android Keystore.
- **Network:** release builds use HTTPS only and refuse user-installed certificates.
- **Not done yet:** encrypting the local database itself (for example with SQLCipher). Android
  10+ phones encrypt storage by default. Require a screen lock on agents' phones via your device
  policy.

## Status

Both modules build: a debug APK, and a minified, R8-shrunk release APK. Android lint reports no
errors. Tests:

- **`core`: 29 JVM tests.** They include signature vectors produced by the server's own signing
  code (`scripts/make_receipt_vectors.py`), so the app and the server agree on the
  receipt format.
- **`app`: 5 Robolectric tests.** They run the real Room database with the real sync engine
  against a server scripted to answer like `app/modules/field.py`: ordering, results copied into
  the agent's records, rejections, offline retries, search and the purge rules.

```bash
./gradlew :core:test :app:testDebugUnitTest
```

**Not yet tested:** the app on a real phone or emulator. Next, in a pilot: camera scanning,
GPS, background sync under battery saver, and sign-in against a staging server.

Versions: OkHttp stays on 5.4.x, because 5.5+ needs compile SDK 37, and that needs Android Gradle
Plugin 9 and Gradle 9. Upgrade all three together.

Not built yet: local database encryption, Hausa/Yoruba/Igbo translations, printing to Bluetooth
receipt printers, and instrumented UI tests.
