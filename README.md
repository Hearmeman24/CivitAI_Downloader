# CivitAI Model Downloader

A local command-line downloader for CivitAI LoRAs, checkpoints, embeddings, and
other model files. It resolves flexible CivitAI identifiers, selects one exact
file, downloads it with aria2, verifies CivitAI's published SHA-256 and size, and
only then makes the result visible under its final filename.

## What it provides

- Model IDs, model-version IDs, AIR strings, model-page URLs, and download URLs
- Exact `+file-id` selection from current CivitAI AIR identifiers
- SHA-256 and exact-size verification for cached and downloaded files
- Resumable aria2 transfers into private `.part` staging files
- Atomic promotion to the final filename after verification
- Real file names for mature-content models: the API is called on civitai.red,
  because civitai.com lists those files only as `LoRA.safetensors`. If a name
  still comes back generic, the uploaded name is taken from the model endpoint
  (same file ID and SHA-256). If that name is generic too (`LoRA`, `model`,
  `pytorch_lora_weights`, ...), the file is saved as
  `<model name>_<version name>.safetensors` so different LoRAs never collide on
  one path. `--filename` still overrides.
- Bounded retries for rate limits, transient server errors, and connection failures
- Output-directory confinement, portable filename validation, and symlink refusal
- Per-filename process locks for concurrent invocations
- Bounded ZIP extraction that keeps only `.safetensors` members
- Two concise structured log lines for a normal successful download

`download_with_aria.py` is the canonical implementation. `download.py` is only a
compatibility entry point and delegates to the same implementation.

## Requirements

- Python 3.10 or newer
- [aria2](https://aria2.github.io/)
- Python packages from `requirements.txt`

Install aria2:

```bash
# Ubuntu/Debian
sudo apt-get install aria2

# macOS
brew install aria2
```

Install the Python dependency:

```bash
python3 -m pip install --requirement requirements.txt
```

To download only the standalone canonical script, use GitHub's raw endpoint:

```bash
curl --fail --location \
  --output download_with_aria.py \
  https://raw.githubusercontent.com/Hearmeman24/CivitAI_Downloader/main/download_with_aria.py
chmod +x download_with_aria.py
python3 -m pip install 'requests==2.34.2'
```

## Authentication

Create a CivitAI API token in your CivitAI account settings and expose it only to
the downloader process:

```bash
export CIVITAI_TOKEN="your-token"
```

The backward-compatible `--token` option is available, but the environment
variable is preferred because command-line arguments may be visible in shell
history and process listings. The CivitAI token is never forwarded to aria2c;
only CivitAI's short-lived signed storage URL is sent to aria2 over standard input.

## Usage

All identifier forms use the same argument:

```bash
# Bare model or version ID, auto-detected
./download_with_aria.py -m 3268303

# Explicit disambiguation
./download_with_aria.py -m model:2834417
./download_with_aria.py -m version:3268303

# Exact AIR file
./download_with_aria.py -m 'civitai:2834417@3268303+3152083'
./download_with_aria.py -m 'urn:air:minimaxh3:lora:civitai:2834417@3268303+3152083'

# Copied CivitAI URLs
./download_with_aria.py -m \
  'https://civitai.com/models/2834417?modelVersionId=3268303'
./download_with_aria.py -m \
  'https://civitai.com/api/download/models/3268303?fileId=3152083'
```

A bare number is checked as both a model and a model-version ID. If it exists in
both namespaces, the downloader stops and asks for `model:<id>` or `version:<id>`
instead of guessing. Prefer the **model version ID** (`modelVersionId=` on the
model page, or the number in `/api/download/models/<versionId>`).

You can also pass `versionId+fileId` when a version ships multiple files.
CivitAI does not expose a public reverse lookup from a bare file ID to its
version, so a `fileId` by itself still requires the complete AIR or URL.

Other options:

```text
-o, --output DIRECTORY   Destination directory; defaults to the current directory
--filename NAME          Portable filename override; paths are rejected
--force                  Re-download and replace only the confined exact target
--token TOKEN            Backward-compatible token input; environment is safer
```

## Concise structured logs

A normal successful download emits exactly two lines:

```text
INFO resolve model=2834417 version=3268303 file=3152083 name=HMNSFW-AIO-V2.5.safetensors format=SafeTensor
OK ready status=downloaded bytes=86040232 sha256=A07732A84FD733085EB5D910F602F918FA7A3658117116927E4329F5951A9D2D files=1 path=/models/HMNSFW-AIO-V2.5.safetensors
```

Cached and resumed downloads use `status=cached` or `status=resumed`. A failure
adds one terminal `ERROR failure stage=... message=...` line; aria2 progress and
multi-line exception dumps are intentionally suppressed.

## LoRA Manager web UI

`lora_manager.py` is a small web page for a running pod: paste a link to
download a LoRA, and browse the LoRAs already on disk. The HearmemanAI ComfyUI
templates start it at boot on port 8190.

```bash
python3 lora_manager.py --loras-dir /workspace/ComfyUI/models/loras --port 8190
```

**Download tab.** Paste any of these:

- A CivitAI model, version, download URL or AIR. When the link names exactly one
  file it downloads straight away. Otherwise the page asks which version and
  which files to fetch. When a version ships several files (fp16/fp32, pruned,
  `.safetensors` and `.pt`, or separate LoRAs), each is listed by file ID and
  any number can be ticked; CivitAI's primary file, else the safetensors one, is
  ticked by default. A link that names a file ID downloads exactly that file. CivitAI files go through `CivitAIDownloader` unchanged,
  so SHA-256 and exact size are verified as for the CLI. Non-LoRA models
  (checkpoints and the like) are refused.
- A Hugging Face file link (`/blob/` links are rewritten to `/resolve/`). Set
  `HF_TOKEN` on the pod for gated or private repos.
- Any other `https://` link to a `.safetensors` file, such as a LoRA Trainer
  delivery link. No checksum is published for these, so the transfer is resumable
  and the finished file must have a valid safetensors header with every tensor
  inside the file. A file that holds no LoRA weight names is saved with a warning.

Arbitrary links are fetched over HTTPS only, and every redirect hop must resolve
to a public address, so the page cannot be used to reach the pod's private network.

**My LoRAs tab.** Lists every `.safetensors`, `.pt` and `.ckpt` file under the LoRA folder. Each
file is hashed once and looked up on CivitAI by hash, so LoRAs that exist on
CivitAI show their name, version, base model, trigger words (click to copy) and
a preview, whatever their filename or where they came from. Results are cached in
`models/loras/.lora-manager/` on the volume. Files can be deleted from the page.

**Token.** Set `CIVITAI_TOKEN` on the template before deploying. If it is
missing, the page offers a password field that keeps a token in the server's
memory for that pod session only; it is never written to disk or sent back to
the browser. The page has no login: anyone with the pod's proxy URL can use it,
like the ComfyUI port itself.

The page is plain HTML and JavaScript with a committed Tailwind stylesheet, so
pods need no Node. It uses the hearmemanai.com design (Sora, near-white pill
buttons, lavender accent) and loads the HearmemanAI logo from hearmemanai.com
rather than shipping an image file; if the site is unreachable the wordmark
text shows on its own. After changing classes in `lora_manager_static/`, rebuild it:

```bash
cd ui && npm ci && npm run build
```

CI fails if the committed `app.css` does not match a fresh build, or if the
page uses a spacing value off the scale (`node ui/check-spacing.mjs`). The
spacing rules and components are in `ui/DESIGN.md`.

## Safety and recovery behavior

- A file is ready only when its exact byte count and SHA-256 match CivitAI metadata.
- A wrong pre-existing file is preserved and the verified download receives a
  unique filename. `--force` replaces only the validated target inside the output
  directory.
- Interrupted downloads remain in a deterministic hidden `.part` file with aria2's
  `.aria2` control file and resume on the next identical invocation.
- Concurrent attempts to write the same filename fail clearly instead of sharing a
  partial file.
- ZIP archives are inspected before extraction. Member count, expanded size,
  compression ratio, output paths, and available disk space are bounded.
- Files other than ZIP and Safetensors are downloaded but never executed. Treat
  pickle-based model formats as untrusted input and prefer Safetensors where possible.

The tool is a local, single-download CLI, not a multi-tenant hosted service. Run it
as a normal user rather than root and choose an output directory with appropriate
filesystem permissions.

## Verification

Install the development tools and run the complete offline suite:

```bash
python3 -m pip install --requirement requirements-dev.txt
python3 -m unittest discover -v
python3 -m py_compile download.py download_with_aria.py lora_manager.py test_*.py
ruff check download.py download_with_aria.py lora_manager.py test_*.py
ruff format --check download.py download_with_aria.py lora_manager.py test_*.py
bandit --quiet --recursive download.py download_with_aria.py lora_manager.py
```

The live integration test downloads the exact AIR fixture into a temporary
directory and verifies its published size, SHA-256, and two-line log contract:

```bash
CIVITAI_INTEGRATION=1 CIVITAI_TOKEN="your-token" \
  python3 -m unittest -v test_integration_civitai
```

GitHub Actions runs the offline suite on Python 3.10, 3.12, and 3.14. The live test
is available through manual workflow dispatch when the repository has a
`CIVITAI_TOKEN` Actions secret.

## License

MIT
