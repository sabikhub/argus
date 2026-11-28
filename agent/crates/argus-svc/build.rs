fn main() {
    // Fixed product identity shared by every installation, never per-machine random.
    //
    // This must be an Argus-owned GUID. It was seeded from a competitor's public
    // documentation during planning and replaced before any release; do not copy a
    // GUID from another vendor's docs, or your install would sit at a path their
    // AV-exclusion guide tells IT to trust.
    const INSTALL_GUID: &str = "6ADA0D1C-3393-4807-B174-DB2A896D0819";
    println!("cargo:rustc-env=ARGUS_INSTALL_GUID={INSTALL_GUID}");
    let organization = std::env::var("ARGUS_ORGANIZATION").unwrap_or_else(|_| "Nexity".into());
    println!("cargo:rustc-env=ARGUS_ORGANIZATION={organization}");
    println!("cargo:rerun-if-env-changed=ARGUS_ORGANIZATION");
    println!("cargo:rerun-if-changed=build.rs");
}
