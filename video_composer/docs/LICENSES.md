# Commercial-use dependency review — Local POC

Reviewed 2026-12-08 against the versions in `uv.lock`, installed wheel notices,
upstream model cards and actual FFmpeg `-L`/build configuration. This is a source
and dependency review for an internal local POC, not a complete binary
redistribution compliance bundle. No renderer SDK fee or paid API is needed.

## Core

- **Python standard library:** PSF license. Baseline composer has no third-party
  Python runtime dependencies.
- **MoneyPrinterTurbo extracted/adapted code:** MIT; keep its copyright and license
  with substantial portions. Exact commit and mapping are in
  [PROVENANCE](../third_party/PROVENANCE.md).
- **FFmpeg:** LGPL/GPL depending on build; the tested Homebrew ffmpeg-full 9.0.2
  reports GPL v3 or later, `--enable-gpl`, `--enable-version3`, and libx264.
  Commercial use is allowed. No FFmpeg binary is committed or bundled here.
  If distributing a worker installer/binary, comply with the actual build's
  notices, corresponding source and component obligations. Calling an executable
  does not remove the executable's own redistribution requirements.
  Codec patents are separate from software copyright licensing.
  Sources: https://ffmpeg.org/legal.html and the `ffmpeg_license`/`ffmpeg` fields
  captured in every render report.
- **libass:** ISC; **FreeType:** FreeType License/GPL dual licensing;
  **HarfBuzz:** MIT-style; **FriBidi:** LGPL; **x264:** GPL (or separate commercial
  licensing). Used through the user's FFmpeg build. Inspect that build's notices
  when redistributing. NVENC requires the user's NVIDIA driver; no NVIDIA SDK or
  driver binary is shipped in this repository.

## Optional ASR / TTS

| Component actually selected | License / commercial position |
|---|---|
| faster-whisper 1.2.1 | MIT; commercial use allowed |
| Whisper multilingual small/tiny weights | Upstream OpenAI Whisper code/model weights MIT; retain notices when distributing weights |
| CTranslate2 4.9.2 | MIT |
| PyAV 18.1.1 | BSD-3-Clause for wrapper; embedded FFmpeg libraries have separate LGPL/GPL notices |
| VieNeu SDK 3.8.7 | Apache-2.0; preserve LICENSE and NOTICE |
| VieNeu-TTS v3 Turbo weights | Model card states Apache-2.0 and commercial output rights for bundled preset voices; use only the reviewed model, not hosted v4 or unrelated legacy checkpoints |
| sea-g2p 0.11.0 | Apache-2.0, checked from installed wheel LICENSE |
| MOSS-Audio-Tokenizer-Nano | Apache-2.0 according to upstream model card; retain attribution |
| ONNX Runtime 1.32.0 | MIT; wheel includes third-party notices |
| SoundFile 0.14.0 | BSD for wrapper; libsndfile underneath is LGPL |
| soxr 1.2.0 / libsoxr | LGPL-2.1-or-later; PFFFT component carries its own notice |

Model sources:

- https://github.com/openai/whisper#license
- https://huggingface.co/Systran/faster-whisper-small
- https://github.com/pnnbao97/VieNeu-TTS/blob/main/LICENSE
- https://github.com/pnnbao97/VieNeu-TTS/blob/main/NOTICE
- https://huggingface.co/pnnbao-ump/VieNeu-TTS-v3-Turbo#-usage-rights--licensing-faq
- https://huggingface.co/OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano

Only bundled preset voices are supported by this POC; no voice-cloning input.
Keep the model card/SDK version used for any commercial release. License terms
of a model must be checked separately from the Python package license.

## Transitive Python dependencies

[python-license-inventory.json](../third_party/python-license-inventory.json)
records all installed distributions, exact versions, declared license and paths
of packaged LICENSE/NOTICE files. Generate on the target machine after
`uv sync --locked --extra tts --extra asr`:

```sh
python scripts/audit_licenses.py
```

The development environment's 84 AI dependency distributions declare permissive
MIT/BSD/Apache/ISC/PSF licenses or commercial-compatible copyleft (MPL/LGPL).
Notable obligations: certifi/orjson/tqdm MPL portions, soxr/libsndfile LGPL,
LLVM exception in llvmlite, bundled binary notices in PyAV/ONNX/numerical wheels.
This classification is based on installed metadata **and** selected wheel license
files; it does not certify every embedded native component. Re-review bundled
native wheels and corresponding source before distributing an installer.

VieNeu includes Gradio as a mandatory SDK dependency. It is installed with the
optional `tts` extra, but the composer does not run Gradio or expose any web service.
Neither CUDA/PyTorch nor the SDK's PDF extra (PyMuPDF) is installed by this POC.
No Edge TTS, MMS-TTS, viXTTS, Remotion or OpenVideo dependency is used.

The optional benchmark extra uses psutil 7.2.2 (BSD-3-Clause). It is not required
by setup.cmd, setup.cmd tts, or the normal compose/render commands. NVIDIA metrics
use the user's nvidia-smi executable; no NVIDIA binaries are bundled.

## User assets

Music, fonts, Flow clips and product media need their own commercial rights.
Demo music/test pattern is generated locally and no stock assets are bundled.
Arial is only requested from the user's system, not redistributed. For consistent
font rendering across machines, supply a commercially usable font file and retain
its license (for example an appropriately licensed SIL OFL font).
