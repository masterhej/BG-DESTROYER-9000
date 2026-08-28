#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    if std::env::args().any(|arg| arg == "--packaged-smoke") {
        std::process::exit(bg_destroyer_desktop_lib::run_packaged_smoke());
    }
    bg_destroyer_desktop_lib::run();
}
