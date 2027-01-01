# Martin's Super Webapp

A mobile-first PWA that you build with itself — use the Build tab to add tabs, menus, and features powered by AI.

Use **Paste** in the Build header to replace an existing tab with a complete pasted HTML document. The replacement is saved in Version History and runs sandboxed. For code you control, **Trust this pasted app** grants same-origin storage access; trusted code can read Superapp settings, including saved API keys and GitHub tokens.

**Live demo:** https://monperrus.github.io/martin-superwebapp/

A push to `main` updates that address and Martin's own copy, https://www.monperrus.net/martin/superapp/index.html; the latter once the tests of the app pass (`.github/workflows/deploy-app.yml`). Each address has its own storage.

## Synchronization

With a GitHub token set in Share (**Contents: read and write** on `monperrus/mws_apps`), every tab is kept the same as its folder `<tab id>/` in that repository, both ways. It runs a few seconds after a change, when the app is opened or shown again, and when the phone is online again; after a failure, again every 5 minutes.

- Changed here: committed, an imported PWA with all its files.
- Changed in the repository: the tab gets the new version. A tab that was opened since the app started is not reloaded, as it may hold a draft or a recording: it offers **Load it**.
- Changed on both sides: nothing is replaced. The tab asks which version to keep; the other one stays in Version History or in the repository's history.
- A new folder in the repository makes no tab by itself: **Add** in the Build header lists the folders without a tab. The tab is sandboxed unless trusted, as with Paste.
- Not synchronized: deletions, labels, `README.md`, `project.json` and `tests/`, and what the tabs store (`localStorage`, IndexedDB).

Whoever can write to that repository can run code in the tabs, and a trusted tab can read the saved keys.

## Inference relay

`inference.luj.fr` refuses calls from web pages (no CORS). `server/superapp-luj.py`, deployed as `https://www.monperrus.net/martin/superapp-luj.py`, makes the call instead: it answers at once with a job id and the app polls, because the gateway of the server stops a script after 30 s. The app sends its own API key; the relay never stores it. To use it, choose that URL in the settings, with a key of luj.fr, the model `deepseek-v4.1-flash` and a timeout of 10 min: a long page takes more than the default 3.

A push to `main` that changes the relay tests and deploys it (`.github/workflows/deploy-relay.yml`).

## Tests

```bash
uv run --no-project --with pytest pytest tests/test_relay.py
uv run --no-project --with pytest --with playwright pytest tests/test_app.py   # CHROME=path of another Chromium
```

## PWA support

Ships with a web app manifest and service worker, so it can be installed as a Progressive Web App and reopened offline after the core assets have been cached once.

## Import a PWA

Use **Import** in the Build header to inspect and snapshot a public HTTPS PWA URL as an editable tab. The importer captures the entry HTML and its CORS-readable, same-origin static resources (scripts, styles, images, fonts, media, and static module dependencies), then shows them as one page, with every file inside, so that it works offline and in a sandbox. The imported code is sandboxed and cannot access this app's local storage, API key, GitHub token, or DOM.

The source site must allow browser CORS requests. Server-side code, authenticated data, files whose address the code builds or fetches while it runs, workers, and the source app's existing browser storage cannot be copied; skipped or remote dependencies are reported before import. Imported snapshots can be edited through Build's tab-file tools and restored through Version History.

## Share a tab

Use the **Share** button in the bottom navigation and choose a share type. **Gist** publishes the selected tab as a public GitHub Gist, then lets you copy or use the native share sheet for the generated link. **GitHub** commits the selected current version to `monperrus/mws_apps`. **Copy’n’paste** copies the complete HTML for the Paste flow. **PWA** sharing is not implemented yet. Publishing needs a GitHub fine-grained personal access token with **Gists: read and write** permission; GitHub commits need **Contents: read and write** access. The token is stored only in the browser's local storage so the field can be prefilled for future publishes.

A shared link has a base64url-encoded `tab` query parameter that points to the public tab-document URL returned by GitHub. The document contains the publishing installation's globally unique `appId` and a version map (`"1"`, `"2"`, and so on), so additional tab versions can be added to the same Gist. Each version repeats `appId` for consistency checks and contains the tab plus its access metadata, local-history metadata (`currentHash`, `previousHash`, and `prompt`), and its ISO-8601 `publishedAt` timestamp. Locally built tabs are read-write. Tabs installed from a shared URL are read-only subscriptions that retain their upstream URL and can only be updated by importing that upstream URL again. After a first publish, the app records the returned URL as `tab.server.url = { type: "gist", value: "https://…" }`; later shares append the next version to that same Gist. Opening a link imports the highest numbered version after confirmation. Older documents without `publishedAt`, `appId`, or access metadata remain supported; they gain the current metadata when next published.

Imported tabs are sandboxed because they contain third-party HTML; consequently, they cannot access the app's local storage.

## Commit a history version

Every entry in **Version History** has a **Commit** button. It commits that version's HTML over HTTPS to the private `monperrus/mws_apps` repository at `<appId>/<tab-id>.html`, creating the app folder or updating the existing tab file. The commit records the version's timestamp, prompt, hash, and app ID in its message. This uses the GitHub token saved through the Share panel; the token needs access to the repository with **Contents: read and write** permission.
