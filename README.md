<div align="center">

# downloadcc

**Search, download movies and TV shows at high speed, and stream or transfer them wirelessly to VLC.**

![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-black)
![Language](https://img.shields.io/badge/Python-3.10%2B-black)
![Accelerator](https://img.shields.io/badge/Rust-Accelerator-black)
![License](https://img.shields.io/badge/License-MIT-black)

<img src="assets/demo.gif" alt="downloadcc demo" width="800">

</div>

## What it does

- **Desktop interface:** Manage search, download queues, and local wireless transfers in a three-tab Graphical User Interface (GUI).
- **Fast parallel search:** Query multiple indexers concurrently with strict timeouts to eliminate hanging searches.
- **High-throughput torrent engine:** Download video files with warm Distributed Hash Table (DHT) persistence, TCP preference, and automatic junk filtering.
- **Wireless VLC streaming and transfer:** Stream in-progress downloads via HTTP partial content or transfer completed files directly to VLC over local Wi-Fi.

## Quick start

```bash
git clone https://github.com/IamOumarIbrahim/downloadcc-vlc-streamer.git
cd downloadcc-vlc-streamer
./install.sh
python3 downloadcc_gui.py
```

## Usage

The Command-Line Interface (CLI) provides direct commands to search media, manage background queues, and transfer files to VLC.

| Command | Action | Default |
|---|---|---|
| `python3 downloadcc.py` | Open interactive title search and downloader | n/a |
| `python3 downloadcc.py "<Query>"` | Search and download a title immediately | n/a |
| `python3 downloadcc.py add "<Query>"` | Search and add a title to the background queue | n/a |
| `python3 downloadcc.py queue` | Display active downloads and queued items | n/a |
| `python3 downloadcc.py start` | Start processing pending downloads in the queue | n/a |
| `python3 downloadcc.py remove <index>` | Remove a specific item from the queue by index | n/a |
| `python3 downloadcc.py clear` | Remove all items from the queue | n/a |
| `python3 downloadcc.py vlc` | Upload downloaded media wirelessly to VLC | n/a |
| `python3 downloadcc.py vlc retry` | Re-upload files that failed in the previous transfer | n/a |

<details>
<summary>Configuration and testing</summary>

### Configuration

Settings are saved automatically from the graphical interface and stored in `~/.downloadcc/config.json`.

| Field | Description | Type |
|---|---|---|
| `output_dir` | Directory where downloaded videos are saved | String |
| `ipad_ip` | Saved Wi-Fi sharing URL for iPad running VLC | String |
| `iphone_ip` | Saved Wi-Fi sharing URL for iPhone running VLC | String |
| `upload_limit_kbps` | Upload speed limit in KB/s (0 for unlimited) | Integer |

### Running tests

Run the unit test suites for both Rust and Python components:

```bash
# Rust accelerator tests
(cd rust_accel && cargo test)

# Python core tests
python3 -m unittest discover -s tests -v
```

</details>

## License

Released under the [MIT License](LICENSE).
