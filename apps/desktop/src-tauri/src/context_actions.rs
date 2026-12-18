use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};

use serde::{Deserialize, Serialize};
use tempfile::NamedTempFile;

pub(crate) const PROCESS_WITH_FLAG: &str = "--process-with";
pub(crate) const MANIFEST_FILE_NAME: &str = "context-actions-v1.json";
#[cfg(target_os = "linux")]
const DESKTOP_ENTRY_NAME: &str = "bg-destroyer-9000-process-with.desktop";
#[cfg(target_os = "windows")]
const WINDOWS_APPLICATION_KEY: &str = "bg-destroyer-9000.exe";
const SUPPORTED_EXTENSIONS: &[&str] = &["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"];

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct ContextActionManifest {
    pub(crate) version: u8,
    pub(crate) installed: bool,
    pub(crate) platform: String,
    pub(crate) executable_path: PathBuf,
    #[serde(default)]
    pub(crate) linux_desktop_entry: Option<PathBuf>,
    #[serde(default)]
    pub(crate) windows_application_key: Option<String>,
    #[serde(default)]
    pub(crate) windows_extension_keys: Vec<String>,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ContextActionStatus {
    pub(crate) platform: String,
    pub(crate) installed: bool,
    pub(crate) reversible: bool,
    pub(crate) executable_path: String,
    pub(crate) detail: Option<String>,
}

impl ContextActionStatus {
    fn from_manifest(manifest: &ContextActionManifest) -> Self {
        Self {
            platform: manifest.platform.clone(),
            installed: manifest.installed,
            reversible: true,
            executable_path: manifest.executable_path.display().to_string(),
            detail: platform_detail(manifest),
        }
    }
}

pub(crate) fn parse_launch_paths<I>(args: I) -> Vec<PathBuf>
where
    I: IntoIterator<Item = String>,
{
    let mut paths = Vec::new();
    let mut process_with = false;
    for arg in args {
        if arg == PROCESS_WITH_FLAG {
            process_with = true;
            continue;
        }
        if arg.starts_with('-') {
            continue;
        }
        let path = PathBuf::from(&arg);
        if path
            .components()
            .any(|component| matches!(component, std::path::Component::ParentDir))
        {
            continue;
        }
        if path.is_absolute() && is_supported_launch_path(&path) {
            paths.push(path);
            continue;
        }
        if process_with && path.exists() && is_supported_launch_path(&path) {
            paths.push(path);
        }
    }
    paths
}

fn is_supported_launch_path(path: &Path) -> bool {
    if !path.is_file() {
        return false;
    }
    path.extension()
        .and_then(|value| value.to_str())
        .is_some_and(|extension| {
            SUPPORTED_EXTENSIONS
                .iter()
                .any(|supported| extension.eq_ignore_ascii_case(supported))
        })
}

pub(crate) fn load_manifest(config_dir: &Path) -> Result<Option<ContextActionManifest>, String> {
    let path = config_dir.join(MANIFEST_FILE_NAME);
    if !path.is_file() {
        return Ok(None);
    }
    let bytes = fs::read(&path)
        .map_err(|error| format!("could not read context action manifest: {error}"))?;
    let manifest = serde_json::from_slice::<ContextActionManifest>(&bytes)
        .map_err(|error| format!("could not decode context action manifest: {error}"))?;
    if manifest.version != 1 {
        return Err("unsupported context action manifest version".to_owned());
    }
    Ok(Some(manifest))
}

fn save_manifest(config_dir: &Path, manifest: &ContextActionManifest) -> Result<(), String> {
    fs::create_dir_all(config_dir)
        .map_err(|error| format!("could not create context action directory: {error}"))?;
    let bytes = serde_json::to_vec_pretty(manifest)
        .map_err(|error| format!("could not encode context action manifest: {error}"))?;
    let mut temporary = NamedTempFile::new_in(config_dir)
        .map_err(|error| format!("could not create context action manifest: {error}"))?;
    temporary
        .write_all(&bytes)
        .and_then(|_| temporary.as_file().sync_all())
        .map_err(|error| format!("could not write context action manifest: {error}"))?;
    temporary
        .persist(config_dir.join(MANIFEST_FILE_NAME))
        .map_err(|error| format!("could not publish context action manifest: {error}"))?;
    Ok(())
}

pub(crate) fn status(executable: &Path, config_dir: &Path) -> Result<ContextActionStatus, String> {
    if let Some(manifest) = load_manifest(config_dir)? {
        return Ok(ContextActionStatus::from_manifest(&manifest));
    }
    Ok(uninstalled_status(executable))
}

pub(crate) fn install(executable: &Path, config_dir: &Path) -> Result<ContextActionStatus, String> {
    let canonical_executable = fs::canonicalize(executable)
        .map_err(|error| format!("could not resolve application executable: {error}"))?;
    if let Some(existing) = load_manifest(config_dir)?
        && existing.installed
    {
        remove_installed(&existing)?;
    }
    let manifest = install_for_platform(&canonical_executable)?;
    save_manifest(config_dir, &manifest)?;
    Ok(ContextActionStatus::from_manifest(&manifest))
}

pub(crate) fn remove(config_dir: &Path) -> Result<ContextActionStatus, String> {
    let Some(manifest) = load_manifest(config_dir)? else {
        return Ok(uninstalled_status(Path::new("")));
    };
    remove_installed(&manifest)?;
    let mut cleared = manifest;
    cleared.installed = false;
    save_manifest(config_dir, &cleared)?;
    Ok(uninstalled_status(&cleared.executable_path))
}

fn uninstalled_status(executable: &Path) -> ContextActionStatus {
    ContextActionStatus {
        platform: current_platform_label(),
        installed: false,
        reversible: true,
        executable_path: executable.display().to_string(),
        detail: Some(uninstalled_detail()),
    }
}

fn current_platform_label() -> String {
    if cfg!(target_os = "windows") {
        "windows".to_owned()
    } else if cfg!(target_os = "macos") {
        "macos".to_owned()
    } else {
        "linux".to_owned()
    }
}

fn uninstalled_detail() -> String {
    if cfg!(target_os = "macos") {
        "Install registers a reversible Finder shortcut helper. Choose Open With → Other → BG Destroyer 9000 and enable Always Open With.".to_owned()
    } else if cfg!(target_os = "windows") {
        "Install adds a reversible Explorer Open with entry for supported images.".to_owned()
    } else {
        "Install adds a reversible desktop Open with entry for supported images.".to_owned()
    }
}

fn platform_detail(manifest: &ContextActionManifest) -> Option<String> {
    if !manifest.installed {
        return Some(uninstalled_detail());
    }
    if cfg!(target_os = "macos") {
        manifest
            .linux_desktop_entry
            .as_ref()
            .map(|path| format!("Finder helper installed at {}", path.display()))
    } else if cfg!(target_os = "linux") {
        manifest
            .linux_desktop_entry
            .as_ref()
            .map(|path| format!("Desktop entry installed at {}", path.display()))
    } else {
        Some("Explorer Open with entry installed for supported images.".to_owned())
    }
}

fn install_for_platform(executable: &Path) -> Result<ContextActionManifest, String> {
    if cfg!(target_os = "linux") {
        install_linux(executable)
    } else if cfg!(target_os = "windows") {
        install_windows(executable)
    } else if cfg!(target_os = "macos") {
        install_macos(executable)
    } else {
        Err("context actions are unsupported on this platform".to_owned())
    }
}

fn remove_installed(manifest: &ContextActionManifest) -> Result<(), String> {
    if cfg!(target_os = "linux") {
        remove_linux(manifest)
    } else if cfg!(target_os = "windows") {
        remove_windows(manifest)
    } else if cfg!(target_os = "macos") {
        remove_macos(manifest)
    } else {
        Ok(())
    }
}

#[cfg(target_os = "linux")]
fn linux_applications_dir() -> Result<PathBuf, String> {
    let home = std::env::var("HOME")
        .map_err(|_| "HOME is not set; cannot install desktop integration".to_owned())?;
    Ok(PathBuf::from(home).join(".local/share/applications"))
}

#[cfg(target_os = "linux")]
fn install_linux(executable: &Path) -> Result<ContextActionManifest, String> {
    let desktop_entry = linux_applications_dir()?.join(DESKTOP_ENTRY_NAME);
    let exec_line = format!(
        "{} {} %F",
        desktop_entry_quote(executable),
        PROCESS_WITH_FLAG
    );
    let desktop_contents = format!(
        "[Desktop Entry]\n\
         Type=Application\n\
         Name=BG Destroyer 9000\n\
         GenericName=Process image with BG Destroyer 9000\n\
         Comment=Remove backgrounds locally with BG Destroyer 9000\n\
         Exec={exec_line}\n\
         Icon=bg-destroyer-desktop\n\
         Terminal=false\n\
         Categories=Graphics;\n\
         MimeType=image/png;image/jpeg;image/webp;image/bmp;image/tiff;\n\
         StartupNotify=true\n\
         NoDisplay=false\n"
    );
    fs::create_dir_all(
        desktop_entry
            .parent()
            .ok_or_else(|| "desktop entry parent is missing".to_owned())?,
    )
    .map_err(|error| format!("could not create applications directory: {error}"))?;
    fs::write(&desktop_entry, desktop_contents)
        .map_err(|error| format!("could not write desktop entry: {error}"))?;
    let _ = std::process::Command::new("update-desktop-database")
        .arg(linux_applications_dir()?)
        .status();
    Ok(ContextActionManifest {
        version: 1,
        installed: true,
        platform: "linux".to_owned(),
        executable_path: executable.to_path_buf(),
        linux_desktop_entry: Some(desktop_entry),
        windows_application_key: None,
        windows_extension_keys: Vec::new(),
    })
}

#[cfg(not(target_os = "linux"))]
fn install_linux(_executable: &Path) -> Result<ContextActionManifest, String> {
    Err("linux desktop integration is unavailable on this platform".to_owned())
}

#[cfg(target_os = "linux")]
fn remove_linux(manifest: &ContextActionManifest) -> Result<(), String> {
    if let Some(path) = &manifest.linux_desktop_entry
        && path.is_file()
    {
        fs::remove_file(path)
            .map_err(|error| format!("could not remove desktop entry: {error}"))?;
        let _ = std::process::Command::new("update-desktop-database")
            .arg(linux_applications_dir()?)
            .status();
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn remove_linux(_manifest: &ContextActionManifest) -> Result<(), String> {
    Ok(())
}

#[cfg(target_os = "windows")]
fn install_windows(executable: &Path) -> Result<ContextActionManifest, String> {
    use winreg::RegKey;
    use winreg::enums::*;

    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    let application_key = format!(r"Software\Classes\Applications\{WINDOWS_APPLICATION_KEY}");
    let shell = hkcu
        .create_subkey(format!(r"{application_key}\shell\processwith"))
        .map_err(|error| format!("could not create Windows shell key: {error}"))?;
    shell
        .0
        .set_value("", &"Process with BG Destroyer 9000")
        .map_err(|error| format!("could not write Windows shell label: {error}"))?;
    let icon = format!("{},0", executable.display());
    shell
        .0
        .set_value("Icon", &icon)
        .map_err(|error| format!("could not write Windows shell icon: {error}"))?;
    let command = format!("{} {} \"%1\"", quote_windows(executable), PROCESS_WITH_FLAG);
    shell
        .0
        .create_subkey("command")
        .map_err(|error| format!("could not create Windows command key: {error}"))?
        .0
        .set_value("", &command)
        .map_err(|error| format!("could not write Windows command: {error}"))?;

    let mut extension_keys = Vec::new();
    for extension in SUPPORTED_EXTENSIONS {
        let key_path = format!(
            r"Software\Classes\SystemFileAssociations\.{extension}\OpenWithList\{WINDOWS_APPLICATION_KEY}"
        );
        hkcu.create_subkey(&key_path)
            .map_err(|error| format!("could not create Windows OpenWithList key: {error}"))?;
        extension_keys.push(key_path);
    }

    Ok(ContextActionManifest {
        version: 1,
        installed: true,
        platform: "windows".to_owned(),
        executable_path: executable.to_path_buf(),
        linux_desktop_entry: None,
        windows_application_key: Some(WINDOWS_APPLICATION_KEY.to_owned()),
        windows_extension_keys: extension_keys,
    })
}

#[cfg(not(target_os = "windows"))]
fn install_windows(_executable: &Path) -> Result<ContextActionManifest, String> {
    Err("windows Explorer integration is unavailable on this platform".to_owned())
}

#[cfg(target_os = "windows")]
fn remove_windows(manifest: &ContextActionManifest) -> Result<(), String> {
    use winreg::RegKey;
    use winreg::enums::*;

    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    if let Some(application_key) = &manifest.windows_application_key {
        let _ = hkcu.delete_subkey_all(format!(r"Software\Classes\Applications\{application_key}"));
    }
    for key_path in &manifest.windows_extension_keys {
        let _ = hkcu.delete_subkey_all(key_path);
    }
    Ok(())
}

#[cfg(not(target_os = "windows"))]
fn remove_windows(_manifest: &ContextActionManifest) -> Result<(), String> {
    Ok(())
}

#[cfg(target_os = "macos")]
fn macos_helper_path() -> Result<PathBuf, String> {
    let home = std::env::var("HOME")
        .map_err(|_| "HOME is not set; cannot install Finder helper".to_owned())?;
    Ok(PathBuf::from(home)
        .join("Library/Application Support/BG Destroyer 9000/process-with.command"))
}

#[cfg(target_os = "macos")]
fn install_macos(executable: &Path) -> Result<ContextActionManifest, String> {
    let helper = macos_helper_path()?;
    if let Some(parent) = helper.parent() {
        fs::create_dir_all(parent)
            .map_err(|error| format!("could not create Finder helper directory: {error}"))?;
    }
    let script = format!(
        "#!/bin/bash\nexec {} {} \"$@\"\n",
        shell_quote(executable),
        PROCESS_WITH_FLAG
    );
    fs::write(&helper, script)
        .map_err(|error| format!("could not write Finder helper: {error}"))?;
    use std::os::unix::fs::PermissionsExt;
    fs::set_permissions(&helper, fs::Permissions::from_mode(0o755))
        .map_err(|error| format!("could not mark Finder helper executable: {error}"))?;
    Ok(ContextActionManifest {
        version: 1,
        installed: true,
        platform: "macos".to_owned(),
        executable_path: executable.to_path_buf(),
        linux_desktop_entry: Some(helper),
        windows_application_key: None,
        windows_extension_keys: Vec::new(),
    })
}

#[cfg(not(target_os = "macos"))]
fn install_macos(_executable: &Path) -> Result<ContextActionManifest, String> {
    Err("macOS Finder integration is unavailable on this platform".to_owned())
}

#[cfg(target_os = "macos")]
fn remove_macos(manifest: &ContextActionManifest) -> Result<(), String> {
    if let Some(path) = &manifest.linux_desktop_entry
        && path.is_file()
    {
        fs::remove_file(path)
            .map_err(|error| format!("could not remove Finder helper: {error}"))?;
    }
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn remove_macos(_manifest: &ContextActionManifest) -> Result<(), String> {
    Ok(())
}

#[cfg(target_os = "linux")]
fn desktop_entry_quote(path: &Path) -> String {
    let text = path.display().to_string();
    let needs_quotes = text
        .chars()
        .any(|ch| ch.is_whitespace() || matches!(ch, '"' | '\\' | '`' | '$' | '\'' | '%' | ';'));
    if !needs_quotes {
        return text;
    }
    let mut escaped = String::with_capacity(text.len() + 2);
    escaped.push('"');
    for ch in text.chars() {
        match ch {
            '"' | '`' | '$' => {
                escaped.push('\\');
                escaped.push(ch);
            }
            '\\' => escaped.push_str("\\\\"),
            '%' => escaped.push_str("%%"),
            other => escaped.push(other),
        }
    }
    escaped.push('"');
    escaped
}

#[cfg(target_os = "macos")]
fn shell_quote(path: &Path) -> String {
    let text = path.display().to_string();
    if text.contains(' ') || text.contains('\'') {
        format!("'{}'", text.replace('\'', "'\\''"))
    } else {
        text
    }
}

#[cfg(target_os = "windows")]
fn quote_windows(path: &Path) -> String {
    format!("\"{}\"", path.display())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_launch_paths_accepts_process_with_flag() {
        let directory = tempfile::tempdir().unwrap();
        let image = directory.path().join("sample.png");
        fs::write(&image, b"png").unwrap();
        let paths = parse_launch_paths(vec![
            PROCESS_WITH_FLAG.to_owned(),
            image.display().to_string(),
        ]);
        assert_eq!(paths, vec![image]);
    }

    #[test]
    fn parse_launch_paths_rejects_parent_directory_traversal() {
        let directory = tempfile::tempdir().unwrap();
        let nested = directory.path().join("sub");
        fs::create_dir_all(&nested).unwrap();
        let image = directory.path().join("sample.png");
        fs::write(&image, b"png").unwrap();
        let traversal = nested.join("..").join("sample.png");
        let paths = parse_launch_paths(vec![
            PROCESS_WITH_FLAG.to_owned(),
            "/tmp/../etc/passwd".to_owned(),
            traversal.display().to_string(),
        ]);
        assert!(paths.is_empty());
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn linux_remove_deletes_desktop_entry() {
        let config = tempfile::tempdir().unwrap();
        let desktop_entry = config.path().join(DESKTOP_ENTRY_NAME);
        fs::write(&desktop_entry, "[Desktop Entry]\nType=Application\n").unwrap();
        let manifest = ContextActionManifest {
            version: 1,
            installed: true,
            platform: "linux".to_owned(),
            executable_path: config.path().join("bg-destroyer"),
            linux_desktop_entry: Some(desktop_entry.clone()),
            windows_application_key: None,
            windows_extension_keys: Vec::new(),
        };
        remove_linux(&manifest).expect("remove");
        assert!(!desktop_entry.is_file());
    }
}
