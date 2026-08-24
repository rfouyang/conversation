# Conversation service on Jetson Thor

This project uses the CUDA 13 wheels in `vendor/`. They are built for Python
3.12 on Jetson Thor (`aarch64`), so do not replace them with PyPI CUDA wheels.

Install the host audio packages once:

```bash
sudo apt update
sudo apt install -y portaudio19-dev gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-libav
```

Install the Python environment and download the models:

```bash
uv sync --frozen
uv run python models/download.py
```

The downloader is idempotent: existing model files are kept. Individual model
groups can also be downloaded with `kws`, `funasr`, or `kokoro`:

```bash
uv run python models/download.py kws funasr
```

The complete download needs about 1.3 GB. Public repositories do not require
login; setting `HF_TOKEN` is optional and provides higher download limits.

The host needs the Jetson Thor CUDA 13 runtime, PortAudio, and GStreamer with
the plugins required to decode `asset/ding.mp4`.

Start the voicebot:

```bash
uv run python component/mrt_voicebot/main.py
```
