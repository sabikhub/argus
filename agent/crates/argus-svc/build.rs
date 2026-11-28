fn main() {
    // Fixed product identity shared by every installation, never per-machine random.
    println!("cargo:rustc-env=ARGUS_INSTALL_GUID=4CEC2908-5CE4-48F0-A717-8FC833D8017A");
    let organization = std::env::var("ARGUS_ORGANIZATION").unwrap_or_else(|_| "Nexity".into());
    println!("cargo:rustc-env=ARGUS_ORGANIZATION={organization}");
    println!("cargo:rerun-if-env-changed=ARGUS_ORGANIZATION");
    println!("cargo:rerun-if-changed=build.rs");
}
