//! AI Music Studio 앱 창.
//!
//! 스튜디오(`studio/server.py`)를 켜고, 그 화면을 창 하나에 보여 주고, 창을 닫으면 함께 끈다.
//! 화면과 계산은 모두 파이썬 서버가 맡는다. 여기서 다시 만들지 않는다.
#![windows_subsystem = "windows"]

use std::{
    fs::{self, File},
    io::{Read, Write},
    net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    ptr::null,
    sync::{
        atomic::{AtomicBool, Ordering::SeqCst},
        Mutex,
    },
    thread::sleep,
    time::{Duration, Instant},
};

use serde_json::{json, Value};
use tauri::{
    webview::{Color, DownloadEvent, NewWindowResponse},
    window::{ProgressBarState, ProgressBarStatus},
    AppHandle, Manager, State, Url, UserAttentionType, Webview, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_window_state::StateFlags;
use windows_sys::Win32::UI::{
    Shell::ShellExecuteW,
    WindowsAndMessaging::{MessageBoxW, IDYES, MB_DEFBUTTON2, MB_ICONWARNING, MB_YESNO, SW_SHOWNORMAL},
};

const NAME: &str = "AI Music Studio";
const HOME: &str = "http://tauri.localhost/index.html"; // 앱에 든 켜지는 화면(ui/index.html)
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const CREATE_NEW_CONSOLE: u32 = 0x0000_0010;

struct Studio {
    root: Option<PathBuf>,
    port: u16,
    server: Mutex<Option<Child>>, // 이 앱이 켠 서버. 검은 창으로 켠 것을 보여 줄 때는 비어 있다
    said: Mutex<Value>,           // 켜지는 화면에 보일 말
    starting: AtomicBool,
    closing: AtomicBool,
    again: AtomicBool, // 끄는 동안 다시 열었다
    working: AtomicBool,
}

// ---------- 스튜디오와 주고받기 ----------

fn unchunk(mut body: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    loop {
        let end = body.windows(2).position(|w| w == b"\r\n")?;
        let line = std::str::from_utf8(&body[..end]).ok()?;
        let n = usize::from_str_radix(line.split(';').next()?.trim(), 16).ok()?;
        body = &body[end + 2..];
        if n == 0 {
            return Some(out);
        }
        if body.len() < n + 2 {
            return None;
        }
        out.extend_from_slice(&body[..n]);
        body = &body[n + 2..];
    }
}

/// 스튜디오에 묻는다. 답하지 않거나 스튜디오가 아니면 None
fn ask(port: u16, path: &str) -> Option<Value> {
    let mut s = TcpStream::connect_timeout(&SocketAddr::from((Ipv4Addr::LOCALHOST, port)), Duration::from_millis(100)).ok()?; // 듣는 곳이 없으면 윈도우는 이 시간을 다 쓴다
    s.set_read_timeout(Some(Duration::from_secs(3))).ok()?;
    write!(s, "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").ok()?;
    let mut raw = Vec::new();
    s.take(1 << 20).read_to_end(&mut raw).ok()?;
    let at = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = String::from_utf8_lossy(&raw[..at]).to_ascii_lowercase();
    let body = &raw[at + 4..];
    if head.contains("transfer-encoding:") && head.contains("chunked") {
        serde_json::from_slice(&unchunk(body)?).ok()
    } else {
        serde_json::from_slice(body).ok()
    }
}

fn ready(port: u16) -> bool {
    ask(port, "/api/health").is_some_and(|v| v["service"] == NAME)
}

// ---------- 켜기 ----------

/// 실행 파일이 있는 곳부터 위로 올라가며 스튜디오 폴더를 찾는다
fn find_root() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    exe.ancestors().skip(1).find(|d| d.join("studio").join("server.py").is_file()).map(Path::to_path_buf)
}

fn say(app: &AppHandle, text: &str) {
    *app.state::<Studio>().said.lock().unwrap() = json!({"text": text, "failed": false, "setup": false, "why": ""});
}

fn fail(app: &AppHandle, text: &str, why: String, setup: bool) {
    *app.state::<Studio>().said.lock().unwrap() = json!({"text": text, "failed": true, "setup": setup, "why": why});
}

fn window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window("main")
}

fn go(app: &AppHandle, url: &str) {
    if let (Some(w), Ok(u)) = (window(app), Url::parse(url)) {
        let _ = w.navigate(u);
    }
}

/// 서버를 켜고, 답하면 켜지는 화면에 갈 곳을 알린다. 이미 켜져 있으면 그것을 보여 준다
fn start(app: &AppHandle) {
    let st = app.state::<Studio>();
    if st.starting.swap(true, SeqCst) {
        return;
    }
    say(app, "스튜디오를 켜는 중...");
    let app = app.clone();
    std::thread::spawn(move || {
        let st = app.state::<Studio>();
        let up = bring_up(&app, &st);
        st.starting.store(false, SeqCst);
        if up && !st.closing.load(SeqCst) {
            *st.said.lock().unwrap() = json!({"go": format!("http://127.0.0.1:{}/", st.port)});
            watch(&app, &st);
        }
    });
}

fn bring_up(app: &AppHandle, st: &Studio) -> bool {
    let free = TcpListener::bind((Ipv4Addr::LOCALHOST, st.port)).is_ok();
    if !free && ready(st.port) {
        return true;
    }
    let Some(root) = &st.root else {
        fail(app, "스튜디오를 찾지 못했습니다.\n이 앱을 studio 폴더가 있는 곳에 두고 다시 열어 주세요.", String::new(), false);
        return false;
    };
    if !free {
        fail(app, &format!("다른 프로그램이 {}번 포트를 쓰고 있어 스튜디오를 켤 수 없습니다.\n그 프로그램을 끄고 다시 켜 주세요.", st.port), String::new(), false);
        return false;
    }
    let Some((python, packages)) = find_python(root) else {
        fail(app, "이 PC에는 아직 파이썬이 준비되지 않았습니다.\n약 300MB를 이 폴더에 받습니다.", String::new(), true);
        return false;
    };
    let mut child = match launch(root, &python, packages.as_deref(), st.port) {
        Ok(c) => c,
        Err(e) => {
            fail(app, "스튜디오를 켜지 못했습니다.", e.to_string(), true);
            return false;
        }
    };
    let (t, mut slow) = (Instant::now(), false);
    let up = loop {
        if ready(st.port) {
            break true;
        }
        if st.closing.load(SeqCst) || t.elapsed() > Duration::from_secs(180) || matches!(child.try_wait(), Ok(Some(_)) | Err(_)) {
            break false;
        }
        if !slow && t.elapsed() > Duration::from_secs(12) {
            slow = true;
            say(app, "스튜디오를 켜는 중...\nPC를 켠 뒤 처음에는 조금 더 걸립니다.");
        }
        sleep(Duration::from_millis(40));
    };
    if !up {
        stop(&mut child, Duration::from_secs(1));
        let why = tail(root, st.port);
        let broken = ["ModuleNotFoundError", "ImportError", "No Python at", "uv trampoline"].iter().any(|k| why.contains(k)); // 파이썬을 다시 준비하면 되는 것
        fail(app, "스튜디오를 켜지 못했습니다.", why, broken);
        return false;
    }
    *st.server.lock().unwrap() = Some(child);
    true
}

fn log_name(port: u16, old: bool) -> String {
    match (port, old) {
        (7880, false) => "app.log".into(),
        (7880, true) => "app.old.log".into(),
        (p, false) => format!("app_{p}.log"),
        (p, true) => format!("app_{p}.old.log"),
    }
}

/// 켤 파이썬과 패키지 폴더. find_python.bat과 같은 순서로 찾는다.
/// `.venv`의 python.exe에는 만든 자리의 경로가 박혀 있어 폴더를 옮기면 켜지지 않는다. 그래서 `python` 폴더의 것을 바로 쓰고 `.venv`에서는 패키지만 가져온다
fn find_python(root: &Path) -> Option<(PathBuf, Option<PathBuf>)> {
    let packages = root.join(".venv").join("Lib").join("site-packages");
    let own = fs::read_dir(root.join("python")).into_iter().flatten().flatten();
    let own = own.filter(|d| d.file_name().to_string_lossy().starts_with("cpython-3.11.")).map(|d| d.path().join("python.exe")).find(|p| p.is_file());
    match own {
        Some(python) if packages.join("fastapi").is_dir() => Some((python, Some(packages))),
        _ => Some(root.join(".venv").join("Scripts").join("python.exe")).filter(|p| p.is_file()).map(|p| (p, None)),
    }
}

fn launch(root: &Path, python: &Path, packages: Option<&Path>, port: u16) -> std::io::Result<Child> {
    let logs = root.join("logs");
    fs::create_dir_all(&logs)?;
    let log = logs.join(log_name(port, false));
    if log.is_file() {
        let _ = fs::rename(&log, logs.join(log_name(port, true)));
    }
    let out = File::create(log)?;
    let mut cmd = Command::new(python);
    if let Some(p) = packages {
        cmd.env("PYTHONPATH", p).env("PYTHONNOUSERSITE", "1").env_remove("PYTHONHOME");
    }
    cmd.arg(root.join("studio").join("server.py"))
        .current_dir(root)
        .envs([("PYTHONUTF8", "1"), ("PYTHONIOENCODING", "utf-8"), ("STUDIO_APP", "1"), ("STUDIO_PORT", &port.to_string())])
        .stdin(Stdio::piped()) // 이 통로가 끊기면 서버가 스스로 끝난다
        .stderr(out.try_clone()?)
        .stdout(out)
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
}

/// 서버가 남긴 마지막 말
fn tail(root: &Path, port: u16) -> String {
    let raw = fs::read(root.join("logs").join(log_name(port, false))).unwrap_or_default();
    let text = String::from_utf8_lossy(&raw);
    let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    lines[lines.len().saturating_sub(12)..].join("\n")
}

/// 서버가 갑자기 꺼지면 켜지는 화면으로 돌아가 알린다
fn watch(app: &AppHandle, st: &Studio) {
    loop {
        sleep(Duration::from_millis(700));
        let mut server = st.server.lock().unwrap();
        let Some(child) = server.as_mut() else { return };
        if st.closing.load(SeqCst) || matches!(child.try_wait(), Ok(None)) {
            continue;
        }
        *server = None;
        drop(server);
        fail(app, "스튜디오가 갑자기 꺼졌습니다.\n만든 곡과 저장한 작업은 그대로 있습니다.", st.root.as_deref().map(|r| tail(r, st.port)).unwrap_or_default(), false);
        go(app, HOME);
        return;
    }
}

// ---------- 끄기 ----------

/// 통로를 끊어 스스로 끝나게 하고, 끝나지 않으면 강제로 끝낸다
fn stop(child: &mut Child, limit: Duration) {
    drop(child.stdin.take());
    let t = Instant::now();
    while matches!(child.try_wait(), Ok(None)) {
        if t.elapsed() > limit {
            let _ = child.kill();
            let _ = child.wait();
            return;
        }
        sleep(Duration::from_millis(50));
    }
}

/// 닫기를 눌렀을 때. 하던 작업이 있으면 물어보고, 적던 가사를 보내고, 서버를 끝낸 뒤 앱을 끝낸다
fn close(app: &AppHandle) {
    let st = app.state::<Studio>();
    if st.closing.swap(true, SeqCst) {
        return;
    }
    let app = app.clone();
    std::thread::spawn(move || {
        let st = app.state::<Studio>();
        let mine = st.server.lock().unwrap().is_some(); // 검은 창으로 켠 스튜디오는 창을 닫아도 그대로 둔다
        if mine {
            let list = ask(st.port, "/api/jobs").unwrap_or_default();
            let names: Vec<&str> = list["jobs"].as_array().into_iter().flatten().filter_map(|j| j["label"].as_str()).collect();
            if !names.is_empty() && !confirm(&app, &format!("아직 하고 있는 작업이 있습니다.\n\n· {}\n\n지금 닫으면 작업이 멈추고 Flash도 꺼집니다. 닫을까요?", names.join("\n· "))) {
                st.closing.store(false, SeqCst);
                return;
            }
        }
        if let Some(w) = window(&app) {
            let _ = w.hide();
        }
        say(&app, "스튜디오를 끄는 중...");
        go(&app, HOME); // 화면을 떠나면 아직 보내지 않은 보컬 가사를 서버로 보낸다(vox.js의 voxSaveNow)
        sleep(Duration::from_millis(if mine { 500 } else { 250 }));
        let t = Instant::now();
        while st.starting.load(SeqCst) && t.elapsed() < Duration::from_secs(5) {
            sleep(Duration::from_millis(50)); // 켜지는 도중에 닫았으면 켜던 서버가 먼저 끝난다
        }
        let child = st.server.lock().unwrap().take();
        if let Some(mut c) = child {
            stop(&mut c, Duration::from_secs(8));
        }
        if !st.again.swap(false, SeqCst) {
            app.exit(0);
            return;
        }
        st.closing.store(false, SeqCst);
        start(&app);
        front(&app);
    });
}

fn front(app: &AppHandle) {
    if let Some(w) = window(app) {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

// ---------- 윈도우 ----------

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

fn confirm(app: &AppHandle, text: &str) -> bool {
    let owner = window(app).and_then(|w| w.hwnd().ok()).map_or(std::ptr::null_mut(), |h| h.0 as _);
    let (text, title) = (wide(text), wide(NAME));
    unsafe { MessageBoxW(owner, text.as_ptr(), title.as_ptr(), MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) == IDYES }
}

/// 폴더나 바깥 주소를 윈도우가 정한 프로그램으로 연다
fn open(what: &str) {
    let what = wide(what);
    unsafe { ShellExecuteW(std::ptr::null_mut(), null(), what.as_ptr(), null(), null(), SW_SHOWNORMAL) };
}

fn open_web(url: &Url) {
    if matches!(url.scheme(), "http" | "https") {
        open(url.as_str());
    }
}

/// 앱 창 안에서 여는 주소: 켜지는 화면과 스튜디오뿐이다
fn inside(url: &Url, port: u16) -> bool {
    match url.host_str() {
        Some("tauri.localhost") => true,
        Some("127.0.0.1") => url.scheme() == "http" && url.port_or_known_default() == Some(port),
        _ => url.as_str() == "about:blank",
    }
}

/// 화면이 창 제목에 적는 진행률(`42% 곡 만들기 · AI Music Studio`)을 작업 표시줄에 그리고, 끝나면 깜빡여 알린다
fn titled(w: &WebviewWindow, title: &str) {
    let st = w.state::<Studio>();
    let _ = w.set_title(title);
    let pct = title.split_once('%').and_then(|(n, _)| n.parse::<u64>().ok());
    let bar = |status, progress| ProgressBarState { status: Some(status), progress };
    if let Some(n) = pct {
        st.working.store(true, SeqCst);
        let _ = w.set_progress_bar(bar(ProgressBarStatus::Normal, Some(n.clamp(1, 100))));
    } else if st.working.swap(false, SeqCst) {
        let _ = w.set_progress_bar(bar(ProgressBarStatus::None, None));
        if !w.is_focused().unwrap_or(true) {
            let _ = w.request_user_attention(Some(UserAttentionType::Informational));
        }
    }
}

/// 받은 파일은 다운로드 폴더에 저장된다. 어디에 어떤 이름으로 저장했는지 화면에 알린다
fn downloaded(w: Webview, event: DownloadEvent) -> bool {
    if let DownloadEvent::Finished { path, success, .. } = event {
        let name = path.as_deref().and_then(Path::file_name).map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        let (text, kind) = if success { (format!("다운로드 폴더에 저장했습니다: {name}"), "success") } else { (format!("저장하지 못했습니다: {name}"), "error") };
        let _ = w.eval(format!("window.showToast?.({}, '{kind}', 6000)", json!(text)));
    }
    true
}

// ---------- 켜지는 화면의 단추 ----------

#[tauri::command]
fn status(st: State<Studio>) -> Value {
    st.said.lock().unwrap().clone()
}

#[tauri::command]
fn retry(app: AppHandle) {
    start(&app);
}

/// setup_pc.bat을 새 창에서 돌린다. 받기 전에 그 창이 먼저 물어본다
#[tauri::command]
fn setup(app: AppHandle, st: State<Studio>) {
    let Some(root) = st.root.clone() else { return };
    say(&app, "새로 열린 창에서 파이썬을 준비하는 중...");
    std::thread::spawn(move || {
        let done = Command::new("cmd").args(["/c", "setup_pc.bat"]).current_dir(&root).creation_flags(CREATE_NEW_CONSOLE).status();
        if done.is_ok_and(|s| s.success()) {
            start(&app);
        } else {
            fail(&app, "파이썬 준비가 끝나지 않았습니다.\n취소했거나 인터넷 연결 문제일 수 있습니다. 다시 눌러 주세요.", String::new(), true);
        }
    });
}

#[tauri::command]
fn logs(st: State<Studio>) {
    if let Some(root) = &st.root {
        open(&root.join("logs").to_string_lossy());
    }
}

fn main() {
    let port = std::env::var("STUDIO_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(7880);
    let mut context = tauri::generate_context!();
    if port != 7880 {
        context.config_mut().identifier += &format!(".{port}"); // 시험용은 창, 설정, 적던 내용을 따로 쓴다
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            // 두 번 열면 먼저 연 창을 앞으로 가져온다
            if app.state::<Studio>().closing.load(SeqCst) {
                app.state::<Studio>().again.store(true, SeqCst);
            } else {
                front(app);
            }
        }))
        .plugin(tauri_plugin_window_state::Builder::default().with_state_flags(StateFlags::SIZE | StateFlags::POSITION | StateFlags::MAXIMIZED).build())
        .manage(Studio {
            root: find_root(),
            port,
            server: Mutex::new(None),
            said: Mutex::new(Value::Null),
            starting: AtomicBool::new(false),
            closing: AtomicBool::new(false),
            again: AtomicBool::new(false),
            working: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![status, retry, setup, logs])
        .setup(move |app| {
            start(app.handle()); // 창이 그려지는 동안 켜기 시작한다
            WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title(NAME)
                .inner_size(1440.0, 900.0)
                .min_inner_size(420.0, 520.0)
                .center()
                .background_color(Color(200, 69, 31, 255))
                .zoom_hotkeys_enabled(true)
                .disable_drag_drop_handler() // 파일을 화면의 올리기 칸에 끌어다 놓을 수 있게
                .on_document_title_changed(|w, title| titled(&w, &title))
                .on_download(downloaded)
                .on_navigation(move |url| {
                    let here = inside(url, port);
                    if !here {
                        open_web(url);
                    }
                    here
                })
                .on_new_window(|url, _| {
                    open_web(&url);
                    NewWindowResponse::Deny
                })
                .build()?;
            Ok(())
        })
        .on_window_event(|w, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                close(w.app_handle());
            }
        })
        .run(context)
        .expect("앱 창을 열지 못했습니다");
}
