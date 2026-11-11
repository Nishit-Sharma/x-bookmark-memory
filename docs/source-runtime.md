# Checked model-free source runtime

The managed source route uses upstream tweetxvault 0.2.5's public base dependency
installation, without its `embed` extra. It does not change upstream files or
replace its embedding function. The base lock contains 35 official PyPI wheel
hashes for CPython 3.12/macOS arm64. Other platforms need a reviewed lock; do not
resolve unpinned replacements automatically.

The candidate installer stages a separate `source-runtime`, installs the complete
hash-required lock, then seals a manifest covering every site-package file
(including bytecode), distribution version and public console entry point. Sealing
refuses unlocked distributions (apart from interpreter-supplied pip), unregistered
files, startup hooks, model modules and drift from the inspected upstream source.
It is an explicit install-time operation on a new candidate runtime, not an
automatic repair during recall. The manifest/lock are trusted deployment inputs;
this is not a sandbox for malicious packages or concurrent runtime mutation.

Every source invocation uses that interpreter with `-I -S -B`: environment/user
paths and startup hooks are disabled and bytecode is not rewritten. Python 3.12's
-S prefix behavior is handled by checking the invoked interpreter's venv config.
Only its sealed site-packages is added to standard-library import paths. Before
CLI dispatch, the bootstrap rechecks file inventory/hashes, entry point, upstream
version/source and model dependency absence. Unexpected files/import paths,
.pth/sitecustomize hooks, package drift and platform/lock mismatch are refused.

The bootstrap invokes the actual installed public console script; upstream has
no `python -m tweetxvault` interface. Only bounded bookmark sync, selected article
refresh, selected export, and their help commands are dispatched to the upstream
CLI. A separate checked `thread read` operation dispatches this package's
standalone read-only thread reader, using upstream transport/auth without model
imports or upstream code modification. It accepts a validated focal post/author,
optional existing browser/profile selection, and at most 90 seconds. The reader
caps traversal at six requests and sixty selected posts; cache/index writes remain
in the main application. Failed isolated reads never fall back to another runtime. Duplicate options,
full/all operations, unrelated model commands and oversized limits are refused.
The installer writes app-runtime/xbookmark-source.json with the exact chosen
source path, including custom non-sibling layouts, and generates shell launchers.
They exec the concrete source interpreter with isolation flags before importing
any app package; ordinary Python guarded console entry points are not exported.
Candidate `tweetxvault`/Helium links point to those generated launchers. Helium compatibility
uses the existing registration/nullable-vector helper, not account/auth recovery.

Receipts identify the source-runtime manifest/lock and report upstream embedding
unavailable in the isolated runtime. Public external executables retain the
no-embedding capability gate. Remote previous-boundary proof remains unknown.
Upstream can still optimize storage, and a timeout can leave source writes committed;
zero embedding work does not mean zero source maintenance or a completed read.

## Executed acceptance

A separate candidate runtime was installed using exact official wheel hashes.
Its source hashes match the inspected 0.2.5. The complete public CLI and actual
sync/finalizer ran with fake auth, HTTP transport and storage; model packages were
absent and pending scan/vector-write methods were forbidden sentinels. Public
help, Helium registration and candidate recall through three checked children
(help, sync, export) were exercised. Hostile PYTHONPATH was ignored. Added .pth,
model module, source and version contamination were refused before CLI dispatch;
synthetic changes were restored. No live HTTP/auth/store/model operation occurred.

The optional installed-runtime tests require an explicit
`XBOOKMARK_TEST_SOURCE_RUNTIME` pointing to the staged candidate. Without it they
are skipped visibly; the recorded full run supplied it and executed every test.
The regular unit tests also reject unbounded operations and non-isolated launch.
No full production installer, real archive migration, live recall, model quality
benchmark or production activation was performed.

Actual generated public launchers are additionally tested with a harmless foreign
app package on PYTHONPATH and a startup-hook marker in a synthetic custom app
venv. Neither executes. A quoted/spaced app path and independently selected
source path pass help, Settings discovery and bundle provenance checks. Session
adapter overrides do not change recorded staged-launcher provenance. The complete
model-rich main installer and production activation remain unexecuted.

The installer resolves relative app/source/bin/skill overrides against its calling
physical working directory before checks or provisioning. Generated mappings and
all three public links therefore use consistent absolute targets, including names
with spaces/quotes and distinct source paths. Actual-shell regression coverage
uses fake provisioning; it does not establish production installation acceptance.

## SOCKS dependency boundary

The application declares `httpx[socks]`, but the reviewed base source lock does not
yet include `socksio`. Its presence in the application does not make it available
inside the isolated source runtime. SOCKS-configured source reads can therefore
fail before a live request. Updating the lock needs verified package hashes and
approved package access, followed by re-staging and verification; do not change
proxy settings or install an unrecorded package into a sealed runtime. Synthetic
transport tests do not establish this live path works.
