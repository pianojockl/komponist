# Komponist for Android

A local-first LilyPond project editor for phones and tablets. Projects are
ordinary folders of `.ly`/`.ily` files stored under the app's private files
directory. Editing and saving work offline; **Render** sends a zip bundle to
your own Komponist server over HTTPS and displays the returned PDF in-app.

## Features

- Create a project, import a single `.ly` file, or import a `.zip` project
  bundle (path-search safe, size-limited).
- Edit the main file and any included files, with a file picker and unsaved
  indicator; local atomic saves.
- Settings for the server URL (`https://` required) and bearer token. The
  token is encrypted with an Android Keystore key; the URL is stored in
  DataStore.
- In-app render progress, LilyPond error display, and page-by-page PDF viewer.
- Catppuccin Material 3 theme (Latte/Mocha following the system).
- JVM tests for zip safety, naming, and URL validation.

## Build

Requires JDK 21 and Android SDK `platforms;android-37.2`,
`build-tools;36.0.0`, and `platform-tools`. From `android/`:

```bash
./gradlew assembleDebug testDebugUnitTest lintDebug
```

CI runs the same command on every push/PR and uploads
`komponist-<versionName>-debug.apk`; tags `v*` publish a GitHub release with
the APK. Install on a device with:

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Bump `versionCode` and `versionName` in `app/build.gradle.kts` before tagging.

## Server

Set up the self-hosted service with [`docs/SERVER.md`](../docs/SERVER.md),
using a TLS reverse proxy (Caddy/nginx) in front of `komponist serve`. Open
**Settings** in the app and enter the `https://` URL and the same bearer
token.
