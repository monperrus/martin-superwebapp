# Martin's Super Webapp

A mobile-first PWA that you build with itself — use the Build tab to add tabs, menus, and features powered by AI.

Use **Paste** in the Build header to replace an existing tab with a complete pasted HTML document. The replacement is saved in Version History and runs sandboxed. For code you control, **Trust this pasted app** grants same-origin storage access; trusted code can read Superapp settings, including saved API keys and GitHub tokens.

**Live demo:** https://monperrus.github.io/martin-superwebapp/

A push to `main` updates that address. Martin's own copy, https://www.monperrus.net/martin/superapp/index.html, is updated by `./deploy.sh` (over ssh). Each address has its own storage.

## Automatic saving

With a GitHub token set in Share (**Contents: read and write** on `monperrus/mws_apps`), every change of a tab is committed to `<tab id>/` of that repository a few seconds later, when the app is opened or shown again, or when the phone is online again; a save that failed is tried again every 5 minutes. An imported PWA is saved with all its files. A file that also changed in the repository since the last save is not replaced: the Build tab names it, and Share → GitHub replaces it on purpose. Deleting a tab deletes nothing in the repository. What the tabs store (`localStorage`) is not saved.

## Inference relay

`inference.luj.fr` refuses calls from web pages (no CORS). `server/superapp-luj.py`, deployed as `https://www.monperrus.net/martin/superapp-luj.py`, makes the call instead: it answers at once with a job id and the app polls, because the gateway of the server stops a script after 30 s. The app sends its own API key; the relay never stores it. To use it, choose that URL in the settings, with a key of luj.fr, the model `deepseek-v4.1-flash` and a timeout of 10 min: a long page takes more than the default 3.

A push to `main` that changes the relay tests and deploys it (`.github/workflows/deploy-relay.yml`).

## Breath

`miniapps/breath/index.html` logs how loud it is near a sleeper, 10 times per second, for a breathing reference; it never stores or sends sound. Create an empty tab, then **Paste** the file over it with **Trust this pasted app** ticked: an untrusted tab has no microphone and no storage. Trusted code can read the saved keys, so the file loads no outside code. It also works opened directly.

## Tests

```bash
uv run --no-project --with pytest pytest tests/test_relay.py
uv run --no-project --with pytest --with playwright pytest tests/test_app.py   # CHROME=path of another Chromium
uv run --no-project --with pytest pytest tests/test_breath_signal.py   # needs node
uv run --no-project --with pytest --with pytest-xdist --with playwright pytest -n 6 tests/test_breath_page.py
```

## PWA support

Ships with a web app manifest and service worker, so it can be installed as a Progressive Web App and reopened offline after the core assets have been cached once.

## Import a PWA

Use **Import** in the Build header to inspect and snapshot a public HTTPS PWA URL as an editable tab. The importer captures the entry HTML and its CORS-readable, same-origin static resources (scripts, styles, images, fonts, media, and static module dependencies), then serves the snapshot offline through this app's service worker. The imported code is sandboxed and cannot access this app's local storage, API key, GitHub token, or DOM.

The source site must allow browser CORS requests. Server-side code, authenticated data, dynamic resource URLs, and the source app's existing browser storage cannot be copied; skipped or remote dependencies are reported before import. Imported snapshots can be edited through Build's tab-file tools and restored through Version History.

## Share a tab

Use the **Share** button in the bottom navigation and choose a share type. **Gist** publishes the selected tab as a public GitHub Gist, then lets you copy or use the native share sheet for the generated link. **GitHub** commits the selected current version to `monperrus/mws_apps`. **Copy’n’paste** copies the complete HTML for the Paste flow. **PWA** sharing is not implemented yet. Publishing needs a GitHub fine-grained personal access token with **Gists: read and write** permission; GitHub commits need **Contents: read and write** access. The token is stored only in the browser's local storage so the field can be prefilled for future publishes.

A shared link has a base64url-encoded `tab` query parameter that points to the public tab-document URL returned by GitHub. The document contains the publishing installation's globally unique `appId` and a version map (`"1"`, `"2"`, and so on), so additional tab versions can be added to the same Gist. Each version repeats `appId` for consistency checks and contains the tab plus its access metadata, local-history metadata (`currentHash`, `previousHash`, and `prompt`), and its ISO-8601 `publishedAt` timestamp. Locally built tabs are read-write. Tabs installed from a shared URL are read-only subscriptions that retain their upstream URL and can only be updated by importing that upstream URL again. After a first publish, the app records the returned URL as `tab.server.url = { type: "gist", value: "https://…" }`; later shares append the next version to that same Gist. Opening a link imports the highest numbered version after confirmation. Older documents without `publishedAt`, `appId`, or access metadata remain supported; they gain the current metadata when next published.

Imported tabs are sandboxed because they contain third-party HTML; consequently, they cannot access the app's local storage.

## Commit a history version

Every entry in **Version History** has a **Commit** button. It commits that version's HTML over HTTPS to the private `monperrus/mws_apps` repository at `<appId>/<tab-id>.html`, creating the app folder or updating the existing tab file. The commit records the version's timestamp, prompt, hash, and app ID in its message. This uses the GitHub token saved through the Share panel; the token needs access to the repository with **Contents: read and write** permission.
