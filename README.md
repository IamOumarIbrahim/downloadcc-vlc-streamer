<div align="center">
  <h1>downloadcc</h1>
  <p><strong>Fast Desktop Media Downloader & Wireless VLC Streamer for iPad / iPhone</strong></p>
  <p>Search, download at full speed, and stream or transfer movies & TV shows straight to VLC over local Wi-Fi — with a responsive desktop GUI and a Rust speed accelerator.</p>

  <p>
    <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python" /></a>
    <a href="https://www.rust-lang.org/"><img src="https://img.shields.io/badge/Rust-Accelerator-DEA584?style=flat-square&logo=rust&logoColor=black" alt="Rust" /></a>
    <a href="https://libtorrent.org/"><img src="https://img.shields.io/badge/Engine-libtorrent%202.x-2EA44F?style=flat-square" alt="libtorrent" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow?style=flat-square" alt="License: MIT" /></a>
  </p>
</div>

<p align="center">
  <img src="assets/demo.gif" alt="downloadcc Demo" width="100%" />
</p>

---

## Why `downloadcc`?

Most torrent + mobile transfer workflows require juggling a browser, a torrent client, manual file renaming, and a separate upload step. **`downloadcc` unifies all of it into one responsive window:**

| Capability | What it does for you |
| :--- | :--- |
| **Responsive Desktop GUI** | Classic `ttk` interface with 3 clear tabs — Search, Queue & Downloads, and VLC Transfer. No CLI commands to memorize. |
| **Sub-2s Rust Parallel Search** | `downloadcc-accel` races Knaben, APIBay, and YTS concurrently with strict timeouts so dead mirrors never hang your search. |
| **High-Throughput `libtorrent` Engine** | Persisted warm DHT across restarts, `prefer_tcp` (no Wi-Fi uTP throttling), swarm-specific trackers, video-only filtering (skips samples/junk), 3× parallel TV downloads, and automatic backup-swarm failover. |
| **iPad / iPhone Ready** | Ranks H.264 / `.mp4` streams highest and flags x265/HEVC or low-seeder torrents before you download. |
| **Zero-Wait VLC Playback** | **Stream While Downloading** over local Wi-Fi (HTTP `206 Partial Content`), auto-discover VLC on your LAN, or push files with the Rust streaming uploader. |

---

## Quick Start

### 1. Clone & Install
```bash
git clone https://github.com/IamOumarIbrahim/downloadcc-vlc-streamer.git
cd downloadcc-vlc-streamer
./install.sh
```

> **Note:** `./install.sh` installs Python dependencies from `requirements.txt` and builds the optional Rust accelerator (`rust_accel/`) if `cargo` is installed. If Rust isn't installed, `downloadcc` falls back to pure Python automatically.

### 2. Launch the Desktop GUI
```bash
python3 downloadcc_gui.py
```

---

## 3-Tab GUI Workflow

1. **Search & Add**
   - Search **Movies**, **TV Shows**, or **All** — click any column header to sort by seeders, title, or iOS compatibility.
   - Pick a TV season from the dropdown, then click **Add to Queue**, **Add & Download Now**, or **Stream While Downloading**.
2. **Queue & Downloads**
   - Watch live status, progress %, speed (`MB/s`), peers, and ETA across parallel downloads.
   - **Cancel Selected**, **Retry Failed** (resumes partial pieces from disk), or click **Send to VLC / Stream** to jump straight to Tab 3 with that item pre-selected.
3. **VLC Transfer & LAN Stream**
   - Click **Auto-Find VLC** to scan your local Wi-Fi for VLC's *Sharing via Wi-Fi* server automatically.
   - Click **Upload to VLC** for Rust-accelerated Wi-Fi transfer (with one-click **Retry Failed**), or **Start LAN Stream (No Upload)** and paste the shown URL into VLC → *Network* → *Open Network Stream*.

---

## Architecture

```mermaid
flowchart LR
    GUI["downloadcc_gui.py (Tkinter)"] -->|Parallel Search| RustSearch["downloadcc-accel (Rust / Tokio)"]
    GUI -->|Warm Persisted DHT| LT["downloadcc.py (libtorrent C++)"]
    RustSearch -->|Live Trackers + .torrent Cache| LT
    GUI -->|256 KB Async Upload / HTTP 206 Stream| RustVLC["downloadcc-accel (vlc-upload / serve)"]
    RustVLC -->|Local Wi-Fi| VLC["VLC on iPad / iPhone"]
```

---

## Configuration (`~/.downloadcc/config.json`)

Settings are saved automatically from the GUI and stored in `~/.downloadcc/config.json`:

| Field | Description | Type |
| :--- | :--- | :--- |
| `output_dir` | Default folder where downloaded movies & shows are saved. | String |
| `ipad_ip` | Saved Wi-Fi Sharing URL of your iPad running VLC (e.g. `http://ipad.local`). | String |
| `iphone_ip` | Saved Wi-Fi Sharing URL of your iPhone running VLC. | String |
| `upload_limit_kbps` | Optional upload cap in KB/s (`0` = unlimited) for ACK protection on asymmetrical Wi-Fi. | Integer |

---

<details>
<summary><strong>CLI Reference (for terminal power users)</strong></summary>

```bash
python3 downloadcc.py "Mr. Robot"      # Interactive search & download
python3 downloadcc.py add "Inception"  # Add item directly to queue
python3 downloadcc.py queue            # View queue status
python3 downloadcc.py start            # Process pending queue items
python3 downloadcc.py remove 1         # Remove item #1 from queue
python3 downloadcc.py clear            # Clear the queue
python3 downloadcc.py vlc              # Upload downloaded video(s) to VLC
python3 downloadcc.py vlc retry        # Retry failed VLC uploads
```

</details>

---

## Development & Tests

Run both the Rust and Python test suites:

```bash
# Rust accelerator unit tests
(cd rust_accel && cargo test)

# Python core unit tests (title matching, episode renaming, failover, thread-safe queue)
python3 -m unittest discover -s tests -v
```

Logs are written to `~/.downloadcc/downloadcc.log` (rotating, 2 MB × 3).

---

## License

MIT License © 2024 [IamOumarIbrahim](https://github.com/IamOumarIbrahim)
