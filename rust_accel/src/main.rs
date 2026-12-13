use std::env;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::pin::Pin;
use std::task::{Context, Poll};
use std::time::{Duration, Instant};

use reqwest::multipart;
use tokio::fs::File;
use tokio::io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncSeekExt, AsyncWriteExt, BufReader, ReadBuf};
use tokio::net::{TcpListener, TcpStream, UdpSocket};
use tokio::time::timeout;
use tokio_util::io::ReaderStream;

const CANDIDATE_TRACKERS: &[&str] = &[
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://explodie.org:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://tracker.theoks.net:6969/announce",
    "udp://opentracker.io:6969/announce",
    "udp://tracker.bittor.pw:1337/announce",
    "udp://tracker.cyberia.is:6969/announce",
    "udp://tracker.ds.is:6969/announce",
    "udp://tracker.0x.tf:6969/announce",
    "udp://tracker1.bt.moack.co.kr:80/announce",
    "udp://tracker2.dler.org:80/announce",
    "udp://retracker01-msk-virt.corbina.net:80/announce",
    "udp://p4p.arenabg.com:1337/announce",
    "udp://movies.zsw.ca:6969/announce",
    "udp://tracker.filemail.com:6969/announce",
    "udp://tracker.fnix.xyz:6969/announce",
    "udp://tracker.ololosh.space:6969/announce",
    "http://tracker.openbittorrent.com:80/announce",
    "http://tracker.opentrackr.org:1337/announce",
    "https://tracker.tamersunion.org:443/announce",
    "https://tracker.gbitt.info:443/announce",
];

#[tokio::main]
async fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        print_usage();
        std::process::exit(1);
    }

    let exit_code = match args[1].as_str() {
        "probe-trackers" => cmd_probe_trackers(&args[2..]).await,
        "search-movies" => cmd_search_movies(&args[2..]).await,
        "search-tv" => cmd_search_tv(&args[2..]).await,
        "fetch-torrent" => cmd_fetch_torrent(&args[2..]).await,
        "find-vlc" => cmd_find_vlc().await,
        "vlc-upload" => cmd_vlc_upload(&args[2..]).await,
        "serve" => cmd_serve(&args[2..]).await,
        "-h" | "--help" | "help" => {
            print_usage();
            0
        }
        other => {
            eprintln!("Unknown subcommand: {other}");
            print_usage();
            1
        }
    };

    if exit_code != 0 {
        std::process::exit(exit_code);
    }
}

fn print_usage() {
    eprintln!("downloadcc-accel - Rust speed accelerator for downloadcc");
    eprintln!("Usage:");
    eprintln!("  downloadcc-accel probe-trackers [--out <path>]");
    eprintln!("  downloadcc-accel search-movies <query>");
    eprintln!("  downloadcc-accel search-tv <query>");
    eprintln!("  downloadcc-accel fetch-torrent <info_hash> <out_path>");
    eprintln!("  downloadcc-accel find-vlc");
    eprintln!("  downloadcc-accel vlc-upload <vlc_url> <file_path>");
    eprintln!("  downloadcc-accel serve <file_path> [--port 8899]");
}

// ---------------------------------------------------------------------------
// 1. Subcommand: probe-trackers (BEP 15 UDP + HTTP async parallel prober)
// ---------------------------------------------------------------------------
async fn cmd_probe_trackers(args: &[String]) -> i32 {
    let mut out_path = default_tracker_cache_path();
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--out" && i + 1 < args.len() {
            out_path = PathBuf::from(&args[i + 1]);
            i += 2;
        } else {
            i += 1;
        }
    }

    let client = reqwest::Client::builder()
        .timeout(Duration::from_millis(1500))
        .build()
        .unwrap();

    let mut handles = Vec::with_capacity(CANDIDATE_TRACKERS.len());
    for (idx, &tracker) in CANDIDATE_TRACKERS.iter().enumerate() {
        let tracker_owned = tracker.to_string();
        let client_clone = client.clone();
        handles.push(tokio::spawn(async move {
            let start = Instant::now();
            let alive = if tracker_owned.starts_with("udp://") {
                probe_udp_tracker(&tracker_owned, 0x1234_0000 + idx as u32).await
            } else {
                probe_http_tracker(&client_clone, &tracker_owned).await
            };
            if alive {
                Some((start.elapsed().as_millis(), tracker_owned))
            } else {
                None
            }
        }));
    }

    let mut live: Vec<(u128, String)> = Vec::new();
    for h in handles {
        if let Ok(Some(item)) = h.await {
            live.push(item);
        }
    }

    live.sort_by_key(|(ms, _)| *ms);
    let ordered: Vec<String> = live.iter().map(|(_, url)| url.clone()).collect();

    if let Some(parent) = out_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }

    match serde_json::to_string_pretty(&ordered) {
        Ok(json) => {
            if let Err(e) = std::fs::write(&out_path, json) {
                eprintln!("Failed to write {}: {e}", out_path.display());
                return 1;
            }
        }
        Err(e) => {
            eprintln!("Serialization error: {e}");
            return 1;
        }
    }

    let summary = serde_json::json!({
        "live": ordered.len(),
        "total": CANDIDATE_TRACKERS.len(),
        "out": out_path.to_string_lossy(),
    });
    println!("{summary}");
    0
}

fn default_tracker_cache_path() -> PathBuf {
    let home = env::var("HOME").unwrap_or_else(|_| ".".to_string());
    PathBuf::from(home).join(".downloadcc").join("live_trackers.json")
}

async fn probe_udp_tracker(url: &str, tx_id: u32) -> bool {
    let rest = match url.strip_prefix("udp://") {
        Some(r) => r,
        None => return false,
    };
    let host_port = rest.split('/').next().unwrap_or("");
    if host_port.is_empty() {
        return false;
    }

    let addr = match timeout(Duration::from_millis(900), tokio::net::lookup_host(host_port)).await {
        Ok(Ok(mut addrs)) => match addrs.find(|a| a.is_ipv4()) {
            Some(a) => a,
            None => return false,
        },
        _ => return false,
    };

    let sock = match UdpSocket::bind("0.0.0.0:0").await {
        Ok(s) => s,
        Err(_) => return false,
    };

    // BEP 15 UDP tracker connect request (16 bytes)
    let mut req = [0u8; 16];
    req[0..8].copy_from_slice(&0x0000_0417_2710_1980u64.to_be_bytes());
    req[8..12].copy_from_slice(&0u32.to_be_bytes()); // action = connect
    req[12..16].copy_from_slice(&tx_id.to_be_bytes());

    if sock.send_to(&req, addr).await.is_err() {
        return false;
    }

    let mut buf = [0u8; 32];
    match timeout(Duration::from_millis(1200), sock.recv_from(&mut buf)).await {
        Ok(Ok((n, _))) if n >= 16 => {
            let action = u32::from_be_bytes([buf[0], buf[1], buf[2], buf[3]]);
            let resp_tx = u32::from_be_bytes([buf[4], buf[5], buf[6], buf[7]]);
            action == 0 && resp_tx == tx_id
        }
        _ => false,
    }
}

async fn probe_http_tracker(client: &reqwest::Client, url: &str) -> bool {
    // Trackers typically respond 400 ("missing info_hash") or 200 when reachable.
    match timeout(Duration::from_millis(1500), client.get(url).send()).await {
        Ok(Ok(resp)) => resp.status().as_u16() < 500,
        _ => false,
    }
}

// ---------------------------------------------------------------------------
// 1b. Subcommand: search-movies (Strict-timeout parallel movie search in Rust)
// ---------------------------------------------------------------------------
#[derive(serde::Serialize)]
struct SearchItem {
    id: String,
    name: String,
    info_hash: String,
    size: u64,
    seeders: u64,
    leechers: u64,
    category: String,
    trackers: Vec<String>,
}

fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(hex_str) = std::str::from_utf8(&bytes[i + 1..i + 3]) {
                if let Ok(val) = u8::from_str_radix(hex_str, 16) {
                    out.push(val);
                    i += 3;
                    continue;
                }
            }
        } else if bytes[i] == b'+' {
            out.push(b' ');
            i += 1;
            continue;
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn extract_trackers_from_magnet(magnet: &str) -> Vec<String> {
    let query = match magnet.split_once('?') {
        Some((_, q)) => q,
        None => return Vec::new(),
    };
    let mut trackers = Vec::new();
    for pair in query.split('&') {
        if let Some(raw) = pair.strip_prefix("tr=") {
            let decoded = percent_decode(raw);
            if (decoded.starts_with("udp://") || decoded.starts_with("http://") || decoded.starts_with("https://"))
                && !trackers.contains(&decoded)
            {
                trackers.push(decoded);
            }
        }
    }
    trackers
}

async fn cmd_fetch_torrent(args: &[String]) -> i32 {
    if args.len() < 2 {
        eprintln!("Usage: downloadcc-accel fetch-torrent <info_hash> <out_path>");
        return 1;
    }
    let hash_upper = args[0].trim().to_ascii_uppercase();
    let out_path = PathBuf::from(&args[1]);
    if hash_upper.len() != 40 || !hash_upper.chars().all(|c| c.is_ascii_hexdigit()) {
        return 1;
    }

    let urls = vec![
        format!("https://itorrents.org/torrent/{hash_upper}.torrent"),
        format!("https://btcache.me/torrent/{hash_upper}"),
    ];

    let client = reqwest::Client::builder()
        .user_agent("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36")
        .connect_timeout(Duration::from_millis(900))
        .timeout(Duration::from_millis(1500))
        .build()
        .unwrap();

    let (tx, mut rx) = tokio::sync::mpsc::channel::<Vec<u8>>(2);
    for url in urls {
        let c = client.clone();
        let tx_c = tx.clone();
        tokio::spawn(async move {
            if let Ok(Ok(resp)) = timeout(Duration::from_millis(1500), c.get(&url).send()).await {
                if resp.status().is_success() {
                    if let Ok(Ok(bytes)) = timeout(Duration::from_millis(1000), resp.bytes()).await {
                        // Valid bencoded .torrent files start with 'd' and are > 100 bytes
                        if bytes.len() > 100 && bytes[0] == b'd' {
                            let _ = tx_c.send(bytes.to_vec()).await;
                        }
                    }
                }
            }
        });
    }
    drop(tx);

    if let Ok(Some(data)) = timeout(Duration::from_millis(1600), rx.recv()).await {
        if let Some(parent) = out_path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        if std::fs::write(&out_path, &data).is_ok() {
            println!("{}", serde_json::json!({"ok": true, "bytes": data.len(), "path": out_path.to_string_lossy()}));
            return 0;
        }
    }
    1
}

async fn cmd_search_movies(args: &[String]) -> i32 {
    if args.is_empty() {
        eprintln!("Usage: downloadcc-accel search-movies <query>");
        return 1;
    }
    let query = args.join(" ");
    let client = reqwest::Client::builder()
        .user_agent("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36")
        .connect_timeout(Duration::from_millis(1500))
        .timeout(Duration::from_millis(2500))
        .build()
        .unwrap();

    let c1 = client.clone();
    let q1 = query.clone();
    let h_knaben = tokio::spawn(async move {
        timeout(Duration::from_millis(2800), fetch_knaben(&c1, &q1, 3000000, "207"))
            .await
            .unwrap_or_default()
    });

    let c2 = client.clone();
    let q2 = query.clone();
    let h_apibay = tokio::spawn(async move {
        timeout(Duration::from_millis(2800), fetch_apibay_movies(&c2, &q2))
            .await
            .unwrap_or_default()
    });

    let c3 = client.clone();
    let q3 = query.clone();
    let h_yts = tokio::spawn(async move {
        timeout(Duration::from_millis(2800), fetch_yts_movies(&c3, &q3))
            .await
            .unwrap_or_default()
    });

    let mut all = Vec::new();
    for h in [h_knaben, h_apibay, h_yts] {
        if let Ok(items) = h.await {
            all.extend(items);
        }
    }

    match serde_json::to_string(&all) {
        Ok(json) => {
            println!("{json}");
            0
        }
        Err(e) => {
            eprintln!("JSON error: {e}");
            1
        }
    }
}

async fn cmd_search_tv(args: &[String]) -> i32 {
    if args.is_empty() {
        eprintln!("Usage: downloadcc-accel search-tv <query>");
        return 1;
    }
    let query = args.join(" ");
    let client = reqwest::Client::builder()
        .user_agent("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36")
        .connect_timeout(Duration::from_millis(1500))
        .timeout(Duration::from_millis(2500))
        .build()
        .unwrap();

    let c1 = client.clone();
    let q1 = query.clone();
    let h_knaben = tokio::spawn(async move {
        timeout(Duration::from_millis(2800), fetch_knaben(&c1, &q1, 2000000, "208"))
            .await
            .unwrap_or_default()
    });

    let c2 = client.clone();
    let q2 = query.clone();
    let h_apibay = tokio::spawn(async move {
        timeout(Duration::from_millis(2800), fetch_apibay_movies(&c2, &q2))
            .await
            .unwrap_or_default()
    });

    let mut all = Vec::new();
    for h in [h_knaben, h_apibay] {
        if let Ok(items) = h.await {
            all.extend(items);
        }
    }

    match serde_json::to_string(&all) {
        Ok(json) => {
            println!("{json}");
            0
        }
        Err(e) => {
            eprintln!("JSON error: {e}");
            1
        }
    }
}

async fn cmd_find_vlc() -> i32 {
    let mut candidates = vec![
        "http://ipad.local".to_string(),
        "http://iphone.local".to_string(),
    ];

    if let Some(local_ip) = detect_local_ipv4().await {
        let octets = local_ip.octets();
        for last in 1u8..=254u8 {
            if last == octets[3] {
                continue;
            }
            candidates.push(format!("http://{}.{}.{}.{}", octets[0], octets[1], octets[2], last));
        }
    }

    let client = reqwest::Client::builder()
        .connect_timeout(Duration::from_millis(450))
        .timeout(Duration::from_millis(750))
        .build()
        .unwrap();

    let sem = std::sync::Arc::new(tokio::sync::Semaphore::new(64));
    let mut handles = Vec::with_capacity(candidates.len());

    for url in candidates {
        let c = client.clone();
        let s = sem.clone();
        handles.push(tokio::spawn(async move {
            let _permit = s.acquire().await.ok()?;
            let resp = timeout(Duration::from_millis(800), c.get(&url).send()).await.ok()?.ok()?;
            if !resp.status().is_success() {
                return None;
            }
            let body = timeout(Duration::from_millis(400), resp.text()).await.ok()?.ok()?;
            let lower = body.to_ascii_lowercase();
            if lower.contains("vlc") || lower.contains("sharing via wi-fi") || lower.contains("upload.json") {
                Some(url)
            } else {
                None
            }
        }));
    }

    let mut found = Vec::new();
    for h in handles {
        if let Ok(Some(u)) = h.await {
            found.push(u);
        }
    }

    println!("{}", serde_json::to_string(&found).unwrap_or_else(|_| "[]".to_string()));
    0
}

async fn detect_local_ipv4() -> Option<std::net::Ipv4Addr> {
    let sock = UdpSocket::bind("0.0.0.0:0").await.ok()?;
    sock.connect("8.8.8.8:80").await.ok()?;
    match sock.local_addr().ok()? {
        std::net::SocketAddr::V4(v4) => Some(*v4.ip()),
        _ => None,
    }
}

async fn fetch_knaben(client: &reqwest::Client, query: &str, category_id: u64, default_cat: &str) -> Vec<SearchItem> {
    let payload = serde_json::json!({
        "query": query,
        "size": 40,
        "order_by": "seeders",
        "order_direction": "desc",
        "categories": [category_id]
    });
    let resp = match client
        .post("https://api.knaben.org/v1")
        .json(&payload)
        .send()
        .await
    {
        Ok(r) if r.status().is_success() => r,
        _ => return Vec::new(),
    };
    let val: serde_json::Value = match resp.json().await {
        Ok(v) => v,
        Err(_) => return Vec::new(),
    };
    let hits = match val.get("hits").and_then(|h| h.as_array()) {
        Some(a) => a,
        None => return Vec::new(),
    };

    let mut out = Vec::with_capacity(hits.len());
    for hit in hits {
        let hash = match hit.get("hash").and_then(|v| v.as_str()) {
            Some(h) if h.len() == 40 => h.to_ascii_uppercase(),
            _ => continue,
        };
        let title = match hit.get("title").and_then(|v| v.as_str()) {
            Some(t) if !t.is_empty() => t.to_string(),
            _ => continue,
        };
        let size = hit.get("bytes").and_then(|v| v.as_u64()).unwrap_or(0);
        let seeders = hit
            .get("liveSeeders")
            .and_then(|v| v.as_u64())
            .or_else(|| hit.get("seeders").and_then(|v| v.as_u64()))
            .unwrap_or(0);
        let leechers = hit
            .get("livePeers")
            .and_then(|v| v.as_u64())
            .or_else(|| hit.get("peers").and_then(|v| v.as_u64()))
            .unwrap_or(0);
        let id = hit
            .get("id")
            .and_then(|v| v.as_str())
            .unwrap_or(&hash)
            .to_string();

        let magnet = hit.get("magnetUrl").and_then(|v| v.as_str()).unwrap_or("");
        let trackers = extract_trackers_from_magnet(magnet);

        out.push(SearchItem {
            id,
            name: title,
            info_hash: hash,
            size,
            seeders,
            leechers,
            category: default_cat.to_string(),
            trackers,
        });
    }
    out
}

async fn fetch_apibay_movies(client: &reqwest::Client, query: &str) -> Vec<SearchItem> {
    let resp = match client
        .get("https://apibay.org/q.php")
        .query(&[("q", query)])
        .send()
        .await
    {
        Ok(r) if r.status().is_success() => r,
        _ => return Vec::new(),
    };
    let arr: Vec<serde_json::Value> = match resp.json().await {
        Ok(v) => v,
        Err(_) => return Vec::new(),
    };
    let mut out = Vec::new();
    for item in arr {
        let id = item.get("id").and_then(|v| v.as_str()).unwrap_or("0");
        if id == "0" {
            continue;
        }
        let hash = match item.get("info_hash").and_then(|v| v.as_str()) {
            Some(h) if h.len() == 40 => h.to_ascii_uppercase(),
            _ => continue,
        };
        let name = match item.get("name").and_then(|v| v.as_str()) {
            Some(n) => n.to_string(),
            None => continue,
        };
        let cat = item.get("category").and_then(|v| v.as_str()).unwrap_or("207").to_string();
        let size = item
            .get("size")
            .and_then(|v| v.as_str().and_then(|s| s.parse().ok()).or_else(|| v.as_u64()))
            .unwrap_or(0);
        let seeders = item
            .get("seeders")
            .and_then(|v| v.as_str().and_then(|s| s.parse().ok()).or_else(|| v.as_u64()))
            .unwrap_or(0);
        let leechers = item
            .get("leechers")
            .and_then(|v| v.as_str().and_then(|s| s.parse().ok()).or_else(|| v.as_u64()))
            .unwrap_or(0);
        out.push(SearchItem {
            id: id.to_string(),
            name,
            info_hash: hash,
            size,
            seeders,
            leechers,
            category: cat,
            trackers: Vec::new(),
        });
    }
    out
}

async fn fetch_yts_movies(client: &reqwest::Client, query: &str) -> Vec<SearchItem> {
    let resp = match client
        .get("https://yts.mx/api/v2/list_movies.json")
        .query(&[("query_term", query)])
        .send()
        .await
    {
        Ok(r) if r.status().is_success() => r,
        _ => return Vec::new(),
    };
    let val: serde_json::Value = match resp.json().await {
        Ok(v) => v,
        Err(_) => return Vec::new(),
    };
    let movies = match val
        .get("data")
        .and_then(|d| d.get("movies"))
        .and_then(|m| m.as_array())
    {
        Some(a) => a,
        None => return Vec::new(),
    };
    let mut out = Vec::new();
    for m in movies {
        let title = m.get("title").and_then(|v| v.as_str()).unwrap_or("Unknown");
        let year = m
            .get("year")
            .and_then(|v| v.as_u64())
            .map(|y| y.to_string())
            .unwrap_or_default();
        let torrents = match m.get("torrents").and_then(|t| t.as_array()) {
            Some(a) => a,
            None => continue,
        };
        for t in torrents {
            let hash = match t.get("hash").and_then(|v| v.as_str()) {
                Some(h) if h.len() == 40 => h.to_ascii_uppercase(),
                _ => continue,
            };
            let quality = t.get("quality").and_then(|v| v.as_str()).unwrap_or("1080p");
            let t_type = t.get("type").and_then(|v| v.as_str()).unwrap_or("web").to_ascii_uppercase();
            let size = t.get("size_bytes").and_then(|v| v.as_u64()).unwrap_or(0);
            let seeders = t.get("seeds").and_then(|v| v.as_u64()).unwrap_or(0);
            let leechers = t.get("peers").and_then(|v| v.as_u64()).unwrap_or(0);
            out.push(SearchItem {
                id: hash.clone(),
                name: format!("{title} ({year}) [{quality}] [{t_type}] [YTS]"),
                info_hash: hash,
                size,
                seeders,
                leechers,
                category: "207".to_string(),
                trackers: Vec::new(),
            });
        }
    }
    out
}

// ---------------------------------------------------------------------------
// 2. Subcommand: vlc-upload (256 KB buffered async streaming multipart upload)
// ---------------------------------------------------------------------------
struct ProgressReader {
    inner: File,
    bytes_read: u64,
    total_size: u64,
    last_emit: Instant,
}

impl ProgressReader {
    fn new(inner: File, total_size: u64) -> Self {
        Self {
            inner,
            bytes_read: 0,
            total_size,
            last_emit: Instant::now() - Duration::from_secs(1),
        }
    }

    fn emit(&mut self, force: bool) {
        if force || self.last_emit.elapsed() >= Duration::from_millis(120) {
            let pct = if self.total_size > 0 {
                (self.bytes_read as f64 / self.total_size as f64) * 100.0
            } else {
                100.0
            };
            let line = serde_json::json!({
                "bytes": self.bytes_read,
                "total": self.total_size,
                "pct": (pct * 10.0).round() / 10.0,
            });
            println!("{line}");
            let _ = io::stdout().flush();
            self.last_emit = Instant::now();
        }
    }
}

impl AsyncRead for ProgressReader {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        let before = buf.filled().len();
        let res = Pin::new(&mut self.inner).poll_read(cx, buf);
        if let Poll::Ready(Ok(())) = &res {
            let n = buf.filled().len() - before;
            if n > 0 {
                self.bytes_read += n as u64;
                let done = self.bytes_read >= self.total_size;
                self.emit(done);
            }
        }
        res
    }
}

async fn cmd_vlc_upload(args: &[String]) -> i32 {
    if args.len() < 2 {
        eprintln!("Usage: downloadcc-accel vlc-upload <vlc_url> <file_path>");
        return 1;
    }

    let vlc_url = args[0].trim_end_matches('/');
    let file_path = Path::new(&args[1]);
    let filename = match file_path.file_name().and_then(|n| n.to_str()) {
        Some(n) => n.to_string(),
        None => {
            eprintln!("Invalid file path: {}", file_path.display());
            return 1;
        }
    };

    let file = match File::open(file_path).await {
        Ok(f) => f,
        Err(e) => {
            eprintln!("Could not open {}: {e}", file_path.display());
            return 1;
        }
    };
    let total_size = match file.metadata().await {
        Ok(m) => m.len(),
        Err(e) => {
            eprintln!("Could not read metadata: {e}");
            return 1;
        }
    };

    let reader = ProgressReader::new(file, total_size);
    let stream = ReaderStream::with_capacity(reader, 256 * 1024);
    let body = reqwest::Body::wrap_stream(stream);

    let part = match multipart::Part::stream_with_length(body, total_size)
        .file_name(filename)
        .mime_str("video/mp4")
    {
        Ok(p) => p,
        Err(e) => {
            eprintln!("Multipart error: {e}");
            return 1;
        }
    };

    let form = multipart::Form::new().part("files[]", part);
    let upload_url = format!("{vlc_url}/upload.json");

    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(600))
        .build()
        .unwrap();

    match client.post(&upload_url).multipart(form).send().await {
        Ok(resp) => {
            let status = resp.status().as_u16();
            if status == 200 || status == 201 || status == 204 {
                let done = serde_json::json!({
                    "bytes": total_size,
                    "total": total_size,
                    "pct": 100.0,
                    "status": status,
                    "done": true,
                });
                println!("{done}");
                let _ = io::stdout().flush();
                0
            } else {
                eprintln!("VLC returned HTTP {status}");
                2
            }
        }
        Err(e) => {
            eprintln!("Upload error: {e}");
            3
        }
    }
}

// ---------------------------------------------------------------------------
// 3. Subcommand: serve (Async HTTP/1.1 Range-request LAN media server)
// ---------------------------------------------------------------------------
async fn cmd_serve(args: &[String]) -> i32 {
    if args.is_empty() {
        eprintln!("Usage: downloadcc-accel serve <file_path> [--port 8899]");
        return 1;
    }

    let file_path = PathBuf::from(&args[0]);
    if !file_path.is_file() {
        eprintln!("File not found: {}", file_path.display());
        return 1;
    }

    let mut port: u16 = 8899;
    let mut i = 1;
    while i < args.len() {
        if args[i] == "--port" && i + 1 < args.len() {
            if let Ok(p) = args[i + 1].parse::<u16>() {
                port = p;
            }
            i += 2;
        } else {
            i += 1;
        }
    }

    let listener = match TcpListener::bind(("0.0.0.0", port)).await {
        Ok(l) => l,
        Err(e) => {
            eprintln!("Failed to bind port {port}: {e}");
            return 1;
        }
    };

    let filename = file_path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("video.mp4")
        .to_string();

    let ready = serde_json::json!({
        "status": "listening",
        "port": port,
        "file": filename,
    });
    println!("{ready}");
    let _ = io::stdout().flush();

    loop {
        match listener.accept().await {
            Ok((stream, _peer)) => {
                let path_clone = file_path.clone();
                tokio::spawn(async move {
                    let _ = handle_http_client(stream, &path_clone).await;
                });
            }
            Err(_) => continue,
        }
    }
}

fn guess_mime(path: &Path) -> &'static str {
    match path.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase().as_str() {
        "mp4" | "m4v" => "video/mp4",
        "mkv" => "video/x-matroska",
        "avi" => "video/x-msvideo",
        "mov" => "video/quicktime",
        _ => "application/octet-stream",
    }
}

async fn handle_http_client(stream: TcpStream, file_path: &Path) -> io::Result<()> {
    let mut reader = BufReader::new(stream);
    let mut request_line = String::new();
    if reader.read_line(&mut request_line).await? == 0 {
        return Ok(());
    }

    let parts: Vec<&str> = request_line.split_whitespace().collect();
    if parts.len() < 2 {
        return Ok(());
    }
    let method = parts[0];
    if method != "GET" && method != "HEAD" {
        let mut s = reader.into_inner();
        s.write_all(b"HTTP/1.1 405 Method Not Allowed\r\nConnection: close\r\n\r\n").await?;
        return Ok(());
    }

    let mut range_header: Option<String> = None;
    loop {
        let mut line = String::new();
        let n = reader.read_line(&mut line).await?;
        if n == 0 || line == "\r\n" || line == "\n" {
            break;
        }
        if let Some((k, v)) = line.split_once(':') {
            if k.trim().eq_ignore_ascii_case("range") {
                range_header = Some(v.trim().to_string());
            }
        }
    }

    let mut socket = reader.into_inner();
    let mut file = File::open(file_path).await?;
    let total_size = file.metadata().await?.len();
    let mime = guess_mime(file_path);

    let (status_line, start, end) = if let Some(rh) = range_header.as_deref() {
        if let Some((s, e)) = parse_byte_range(rh, total_size) {
            ("HTTP/1.1 206 Partial Content", s, e)
        } else {
            let resp = format!(
                "HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{total_size}\r\nConnection: close\r\n\r\n"
            );
            socket.write_all(resp.as_bytes()).await?;
            return Ok(());
        }
    } else {
        ("HTTP/1.1 200 OK", 0, total_size.saturating_sub(1))
    };

    let content_len = if total_size == 0 { 0 } else { end - start + 1 };
    let mut headers = format!(
        "{status_line}\r\nContent-Type: {mime}\r\nAccept-Ranges: bytes\r\nContent-Length: {content_len}\r\nConnection: close\r\n"
    );
    if status_line.contains("206") {
        headers.push_str(&format!("Content-Range: bytes {start}-{end}/{total_size}\r\n"));
    }
    headers.push_str("\r\n");
    socket.write_all(headers.as_bytes()).await?;

    if method == "HEAD" || content_len == 0 {
        return Ok(());
    }

    file.seek(io::SeekFrom::Start(start)).await?;
    let mut remaining = content_len;
    let mut buf = vec![0u8; 256 * 1024];
    while remaining > 0 {
        let to_read = (remaining as usize).min(buf.len());
        let n = file.read(&mut buf[..to_read]).await?;
        if n == 0 {
            break;
        }
        socket.write_all(&buf[..n]).await?;
        remaining -= n as u64;
    }
    socket.flush().await?;
    Ok(())
}

fn parse_byte_range(header: &str, total: u64) -> Option<(u64, u64)> {
    if total == 0 {
        return None;
    }
    let spec = header.strip_prefix("bytes=")?;
    let first = spec.split(',').next()?.trim();
    let (s_str, e_str) = first.split_once('-')?;

    if s_str.is_empty() {
        let suffix: u64 = e_str.parse().ok()?;
        if suffix == 0 {
            return None;
        }
        let start = total.saturating_sub(suffix);
        return Some((start, total - 1));
    }

    let start: u64 = s_str.parse().ok()?;
    if start >= total {
        return None;
    }
    let end = if e_str.is_empty() {
        total - 1
    } else {
        e_str.parse::<u64>().ok()?.min(total - 1)
    };
    if start > end {
        return None;
    }
    Some((start, end))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_byte_range_standard() {
        assert_eq!(parse_byte_range("bytes=0-9", 100), Some((0, 9)));
        assert_eq!(parse_byte_range("bytes=50-", 100), Some((50, 99)));
        assert_eq!(parse_byte_range("bytes=-10", 100), Some((90, 99)));
        assert_eq!(parse_byte_range("bytes=0-999", 100), Some((0, 99)));
    }

    #[test]
    fn test_parse_byte_range_invalid() {
        assert_eq!(parse_byte_range("bytes=100-110", 100), None);
        assert_eq!(parse_byte_range("bytes=50-40", 100), None);
        assert_eq!(parse_byte_range("bytes=-0", 100), None);
        assert_eq!(parse_byte_range("bytes=0-1", 0), None);
        assert_eq!(parse_byte_range("invalid", 100), None);
    }

    #[test]
    fn test_guess_mime() {
        assert_eq!(guess_mime(Path::new("movie.mp4")), "video/mp4");
        assert_eq!(guess_mime(Path::new("show.MKV")), "video/x-matroska");
        assert_eq!(guess_mime(Path::new("clip.mov")), "video/quicktime");
        assert_eq!(guess_mime(Path::new("file.bin")), "application/octet-stream");
    }

    #[test]
    fn test_extract_trackers_from_magnet() {
        let m = "magnet:?xt=urn:btih:ABC&dn=Test&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337%2Fannounce&tr=http%3A%2F%2Fexample.com%2Fannounce&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337%2Fannounce";
        let trs = extract_trackers_from_magnet(m);
        assert_eq!(
            trs,
            vec![
                "udp://tracker.opentrackr.org:1337/announce".to_string(),
                "http://example.com/announce".to_string(),
            ]
        );
    }
}
