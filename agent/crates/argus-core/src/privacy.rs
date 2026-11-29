//! Privacy matching for capture suppression.
//!
//! The company configures app names and URL patterns that must never be captured.
//! A bug here leaks passwords or bank details into uploaded data, so the matcher
//! is deliberately conservative: anything that *might* match is treated as
//! private, and an unparseable URL is private rather than public.
//!
//! Patterns are case-insensitive globs. `*` matches any run of characters within
//! one host or path, `**` is not special (treated as `*`). Matching is anchored:
//! a pattern must match the whole app name or the whole URL host+path, so
//! `bank` does not silently match `bankruptcy.example`.

use crate::config::PrivacyConfig;

/// Why a capture was suppressed. Carried into health/logs so an operator can see
/// that privacy filtering is working rather than capture being silently broken.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PrivateReason {
    App,
    Url,
    /// The URL could not be parsed, so we refuse to treat it as safe.
    UnparseableUrl,
}

#[derive(Debug, Clone)]
pub struct PrivacyFilter {
    apps: Vec<String>,
    urls: Vec<String>,
}

impl PrivacyFilter {
    pub fn new(config: &PrivacyConfig) -> Self {
        PrivacyFilter {
            apps: config.apps.iter().map(|s| normalize(s)).collect(),
            urls: config.url_patterns.iter().map(|s| normalize(s)).collect(),
        }
    }

    /// True when nothing is configured, so callers can skip work.
    pub fn is_empty(&self) -> bool {
        self.apps.is_empty() && self.urls.is_empty()
    }

    /// Check a foreground app and its URL. Returns the first reason it is private.
    pub fn check(&self, app: &str, url: &str) -> Option<PrivateReason> {
        let app_norm = normalize(app);
        if self.apps.iter().any(|p| glob_match(p, &app_norm)) {
            return Some(PrivateReason::App);
        }
        if url.is_empty() {
            return None;
        }
        let Some(target) = url_match_target(url) else {
            return Some(PrivateReason::UnparseableUrl);
        };
        if self.urls.iter().any(|p| url_pattern_matches(p, &target)) {
            return Some(PrivateReason::Url);
        }
        None
    }
}

/// A URL reduced for matching: the full `host/path` and the host alone.
struct UrlTarget {
    host_and_path: String,
    host: String,
}

/// A URL pattern matches when it matches the `host/path`, the `host/path` plus a
/// trailing sub-path, or the host alone.
///
/// Matching the host alone means `*.bank.com.bd` covers every page on that site,
/// which is what people mean when they list a bank. Allowing a sub-path means
/// `admin.example/private` also covers `admin.example/private/notes`. Both
/// directions fail closed: requiring an exact path would silently leak the pages
/// beneath a path an admin believes is fully private.
fn url_pattern_matches(pattern: &str, target: &UrlTarget) -> bool {
    if glob_match(pattern, &target.host_and_path) || glob_match(pattern, &target.host) {
        return true;
    }
    // Directory prefix: `p` matches `host_and_path` followed by `/...`.
    let mut prefix = pattern.to_string();
    if !prefix.ends_with('*') {
        prefix.push_str("/*");
    }
    glob_match(&prefix, &target.host_and_path)
}

fn normalize(s: &str) -> String {
    s.trim().to_ascii_lowercase()
}

/// Reduce a URL to `host/path` for matching, dropping scheme, port, query and
/// fragment. A query string is user data and must not influence matching either
/// way; the path is enough to distinguish bank pages.
///
/// Returns `None` when the input does not look like a URL, which the caller
/// treats as private.
fn url_match_target(url: &str) -> Option<UrlTarget> {
    let rest = url.split_once("://").map(|(_, r)| r).unwrap_or(url);
    // A real URL has no spaces; a title pasted by mistake does. Treat anything
    // with whitespace or no dotted host as unparseable so it fails closed.
    if rest.is_empty() || rest.chars().any(char::is_whitespace) {
        return None;
    }
    let rest = rest.split(['?', '#']).next().unwrap_or(rest);
    let mut parts = rest.splitn(2, '/');
    let mut host = parts.next().unwrap_or("");
    let path = parts.next().unwrap_or("");
    // Strip userinfo and port from the authority.
    if let Some(at) = host.rfind('@') {
        host = &host[at + 1..];
    }
    if let Some(colon) = host.rfind(':') {
        // Only treat this as a port when the suffix is numeric, so IPv6 stays intact.
        if host[colon + 1..].chars().all(|c| c.is_ascii_digit()) && !host.starts_with('[') {
            host = &host[..colon];
        }
    }
    // Require a dot (or an IPv6 literal) so a stray word is not mistaken for a host.
    if host.is_empty() || !(host.contains('.') || host.starts_with('[')) {
        return None;
    }
    let host = normalize(host);
    Some(UrlTarget {
        host_and_path: if path.is_empty() {
            host.clone()
        } else {
            format!("{}/{}", host, normalize(path))
        },
        host,
    })
}

/// Anchored, case-insensitive glob where `*` matches any run of characters.
fn glob_match(pattern: &str, text: &str) -> bool {
    let p: Vec<char> = pattern.chars().collect();
    let t: Vec<char> = text.chars().collect();
    // Iterative backtracking match; `star` remembers the last `*` position so a
    // failed extension can retry from one character later.
    let (mut pi, mut ti) = (0usize, 0usize);
    let mut star: Option<(usize, usize)> = None;
    while ti < t.len() {
        if pi < p.len() && (p[pi] == t[ti]) {
            pi += 1;
            ti += 1;
        } else if pi < p.len() && p[pi] == '*' {
            star = Some((pi, ti));
            pi += 1;
        } else if let Some((sp, st)) = star {
            pi = sp + 1;
            ti = st + 1;
            star = Some((sp, st + 1));
        } else {
            return false;
        }
    }
    while pi < p.len() && p[pi] == '*' {
        pi += 1;
    }
    pi == p.len()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn filter(apps: &[&str], urls: &[&str]) -> PrivacyFilter {
        PrivacyFilter::new(&PrivacyConfig {
            apps: apps.iter().map(|s| s.to_string()).collect(),
            url_patterns: urls.iter().map(|s| s.to_string()).collect(),
        })
    }

    // --- glob ---

    #[test]
    fn glob_is_anchored_not_substring() {
        assert!(glob_match("bank", "bank"));
        assert!(!glob_match("bank", "bankruptcy"));
        assert!(!glob_match("bank", "mybank"));
    }

    #[test]
    fn glob_star_matches_any_run() {
        assert!(glob_match("*.bank.com.bd", "login.bank.com.bd"));
        assert!(glob_match("bank.*", "bank.example"));
        assert!(glob_match("*bank*", "mybanknow"));
        assert!(!glob_match("*.bank.com.bd", "bank.com.bd.evil.example"));
    }

    #[test]
    fn glob_handles_repeated_stars() {
        assert!(glob_match("a*b*c", "axxbyyc"));
        assert!(glob_match("**", "anything"));
        assert!(!glob_match("a*b*c", "axxbyy"));
    }

    // --- url reduction ---

    #[test]
    fn url_reduces_to_host_and_path() {
        let t = url_match_target("https://bank.example/login?x=1").unwrap();
        assert_eq!(t.host_and_path, "bank.example/login");
        assert_eq!(t.host, "bank.example");
        assert_eq!(
            url_match_target("https://bank.example")
                .unwrap()
                .host_and_path,
            "bank.example"
        );
        assert_eq!(
            url_match_target("https://bank.example:8443/a")
                .unwrap()
                .host,
            "bank.example"
        );
        assert_eq!(
            url_match_target("https://user:pw@bank.example/a")
                .unwrap()
                .host,
            "bank.example"
        );
    }

    #[test]
    fn url_query_cannot_influence_matching() {
        // A public site with a private-looking query must stay public.
        let t = url_match_target("https://public.example/x?next=bank.com.bd").unwrap();
        assert_eq!(t.host_and_path, "public.example/x");
    }

    #[test]
    fn garbage_url_is_rejected_so_it_is_treated_as_private() {
        assert!(url_match_target("").is_none());
        assert!(url_match_target("://").is_none());
        assert!(
            url_match_target("not a url").is_none(),
            "whitespace is not a URL"
        );
        assert!(url_match_target("randomword").is_none(), "no dotted host");
    }

    // --- filter ---

    #[test]
    fn empty_filter_lets_everything_through() {
        let f = filter(&[], &[]);
        assert!(f.is_empty());
        assert_eq!(f.check("chrome.exe", "https://anything.example"), None);
    }

    #[test]
    fn app_match_is_case_insensitive() {
        let f = filter(&["Bkash.exe"], &[]);
        assert_eq!(f.check("bkash.EXE", ""), Some(PrivateReason::App));
    }

    #[test]
    fn url_pattern_matches_host_and_path() {
        let f = filter(&[], &["*.bank.com.bd", "pay.example/*"]);
        assert_eq!(
            f.check("chrome.exe", "https://login.bank.com.bd/secure"),
            Some(PrivateReason::Url)
        );
        assert_eq!(
            f.check("chrome.exe", "https://pay.example/invoice/9"),
            Some(PrivateReason::Url)
        );
        assert_eq!(f.check("chrome.exe", "https://news.example"), None);
    }

    #[test]
    fn host_pattern_covers_all_paths_on_that_host() {
        // An admin listing a bank should not have to add `/*` for each page.
        let f = filter(&[], &["*.bank.com.bd"]);
        for url in [
            "https://login.bank.com.bd/",
            "https://login.bank.com.bd/accounts/123/statements",
            "https://login.bank.com.bd/pay?to=99",
        ] {
            assert_eq!(
                f.check("chrome.exe", url),
                Some(PrivateReason::Url),
                "{url}"
            );
        }
    }

    #[test]
    fn unparseable_url_is_private_not_public() {
        let f = filter(&[], &["*.bank.com.bd"]);
        assert_eq!(
            f.check("chrome.exe", "not a url"),
            Some(PrivateReason::UnparseableUrl)
        );
    }

    #[test]
    fn app_match_wins_over_url_check() {
        let f = filter(&["keepass.exe"], &["*.bank.com.bd"]);
        assert_eq!(
            f.check("KeePass.exe", "https://news.example"),
            Some(PrivateReason::App)
        );
    }

    #[test]
    fn empty_url_skips_url_matching() {
        // A non-browser app has no URL; it must not be flagged as unparseable.
        let f = filter(&[], &["*.bank.com.bd"]);
        assert_eq!(f.check("notepad.exe", ""), None);
    }

    #[test]
    fn lookalike_domain_is_not_treated_as_private() {
        let f = filter(&[], &["bank.com.bd"]);
        assert_eq!(
            f.check("chrome.exe", "https://bank.com.bd.evil.example/x"),
            None
        );
        assert_eq!(f.check("chrome.exe", "https://mybank.com.bd/x"), None);
    }

    #[test]
    fn path_specific_pattern_does_not_match_other_paths() {
        let f = filter(&[], &["admin.example/private"]);
        assert_eq!(
            f.check("chrome.exe", "https://admin.example/private/a"),
            Some(PrivateReason::Url)
        );
        assert_eq!(f.check("chrome.exe", "https://admin.example/public"), None);
    }
}
