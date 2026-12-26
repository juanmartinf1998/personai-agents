// The desktop app is a native window that opens your private server.
// The URL is set in tauri.conf.json (app.windows[0].url).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("failed to start the app");
}
