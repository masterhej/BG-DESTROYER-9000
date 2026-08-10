# Security policy

Please report vulnerabilities privately to the repository owner rather than opening a public issue. Include the affected version, platform, reproduction steps, and whether a crafted image or model file is required.

Security invariants:

- No telemetry, analytics, accounts, image upload, or remote inference.
- Release model downloads use HTTPS, immutable or stable artifact URLs, exact byte counts, and SHA-256 verification before installation.
- Model and image writes use temporary files and final persistence; failed operations must not masquerade as successful output.
- The Tauri content security policy denies arbitrary remote content and scripts.
- CI actions are pinned to full commit SHAs. Release signing keys live only in protected CI environments.
- Image decoders and ONNX Runtime are untrusted-input boundaries. Dependency security updates must not be deferred without a written reason.

Supported versions are the latest published release only until the project establishes an LTS policy.

