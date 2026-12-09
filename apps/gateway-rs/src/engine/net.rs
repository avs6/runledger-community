//! IP addresses and networks with Python `ipaddress` semantics.
//!
//! The IP ACL, the trusted-proxy walk and the SSRF check are decided by the Python
//! `ipaddress` module in the preflight. These helpers give the same answers: an IPv4
//! address is never inside an IPv6 network (no v4-mapped matching), `strict=False`
//! networks accept host bits and a dotted netmask, and the "blocked" ranges are those of
//! `is_private` / `is_loopback` / `is_link_local` / `is_multicast` / `is_reserved` /
//! `is_unspecified` plus 100.64.0.0/10.

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Net {
    addr: IpAddr,
    prefix: u8,
}

fn v4_bits(a: Ipv4Addr) -> u32 {
    u32::from(a)
}

fn v6_bits(a: Ipv6Addr) -> u128 {
    u128::from(a)
}

impl Net {
    /// `ipaddress.ip_network(value, strict=False)`; None where Python raises ValueError.
    pub fn parse(value: &str) -> Option<Net> {
        let (addr_part, prefix_part) = match value.split_once('/') {
            Some((a, p)) => (a, Some(p)),
            None => (value, None),
        };
        let addr: IpAddr = parse_ip(addr_part)?;
        let max = if addr.is_ipv4() { 32u8 } else { 128u8 };
        let prefix = match prefix_part {
            None => max,
            Some(p) if !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()) => {
                let n: u32 = p.parse().ok()?;
                if n > max as u32 {
                    return None;
                }
                n as u8
            }
            Some(p) => {
                // IPv4 netmask or hostmask form ("255.255.255.0" / "0.0.0.255").
                let mask: Ipv4Addr = if addr.is_ipv4() {
                    p.parse().ok()?
                } else {
                    return None;
                };
                let bits = v4_bits(mask);
                let ones = bits.leading_ones();
                if bits == u32::MAX.checked_shl(32 - ones).unwrap_or(0) {
                    ones as u8
                } else {
                    let inv = !bits;
                    let ones = inv.leading_ones();
                    if inv == u32::MAX.checked_shl(32 - ones).unwrap_or(0) {
                        (32 - bits.trailing_ones()) as u8
                    } else {
                        return None;
                    }
                }
            }
        };
        Some(Net { addr, prefix })
    }

    pub fn contains(&self, ip: &IpAddr) -> bool {
        match (self.addr, ip) {
            (IpAddr::V4(net), IpAddr::V4(ip)) => {
                let mask = if self.prefix == 0 {
                    0
                } else {
                    u32::MAX << (32 - self.prefix)
                };
                v4_bits(net) & mask == v4_bits(*ip) & mask
            }
            (IpAddr::V6(net), IpAddr::V6(ip)) => {
                let mask = if self.prefix == 0 {
                    0
                } else {
                    u128::MAX << (128 - self.prefix)
                };
                v6_bits(net) & mask == v6_bits(*ip) & mask
            }
            _ => false,
        }
    }
}

/// `ipaddress.ip_address(value)`: no surrounding whitespace, IPv6 zone ids allowed.
pub fn parse_ip(value: &str) -> Option<IpAddr> {
    if let Ok(ip) = value.parse::<IpAddr>() {
        return Some(ip);
    }
    // "fe80::1%eth0": Python keeps the scope id; it never changes membership.
    let (base, zone) = value.split_once('%')?;
    if zone.is_empty() {
        return None;
    }
    base.parse::<Ipv6Addr>().ok().map(IpAddr::V6)
}

/// TRUSTED_PROXIES as `_trusted_networks` reads it (bad entries skipped).
pub fn parse_networks(values: &[String]) -> Vec<Net> {
    values
        .iter()
        .flat_map(|v| v.split(','))
        .map(|p| p.trim())
        .filter(|p| !p.is_empty())
        .filter_map(Net::parse)
        .collect()
}

/// `services/security.get_client_ip` with the given trusted networks.
pub fn client_ip(
    x_forwarded_for: Option<&str>,
    peer: Option<&str>,
    trusted: &[Net],
) -> Option<String> {
    let is_trusted = |value: Option<&str>| -> bool {
        match parse_ip(value.unwrap_or("").trim()) {
            Some(ip) => trusted.iter().any(|n| n.contains(&ip)),
            None => false,
        }
    };
    let xff = match x_forwarded_for {
        Some(v) if !v.is_empty() => v,
        _ => return peer.map(str::to_string),
    };
    if !is_trusted(peer) {
        return peer.map(str::to_string);
    }
    let mut client = peer.map(str::to_string);
    for hop in xff.split(',').map(|p| p.trim()).rev() {
        if parse_ip(hop).is_none() {
            break;
        }
        client = Some(hop.to_string());
        if !is_trusted(Some(hop)) {
            break;
        }
    }
    client
}

fn in_any(ip: &IpAddr, nets: &[&str]) -> bool {
    nets.iter()
        .filter_map(|n| Net::parse(n))
        .any(|n| n.contains(ip))
}

const V4_PRIVATE: &[&str] = &[
    "0.0.0.0/8",
    "10.0.0.0/8",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/29",
    "192.0.0.170/31",
    "192.0.2.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "240.0.0.0/4",
    "255.255.255.255/32",
];

const V6_PRIVATE: &[&str] = &[
    "::1/128",
    "::/128",
    "::ffff:0:0/96",
    "100::/64",
    "2001::/23",
    "2001:db8::/32",
    "2001:10::/28",
    "fc00::/7",
    "fe80::/10",
];

const V6_RESERVED: &[&str] = &[
    "::/8", "100::/8", "200::/7", "400::/6", "800::/5", "1000::/4", "4000::/3", "6000::/3",
    "8000::/3", "a000::/3", "c000::/3", "e000::/4", "f000::/5", "f800::/6", "fe00::/9",
];

/// `services/egress._blocked_ip`.
pub fn blocked_ip(ip: &IpAddr) -> bool {
    let ip = match ip {
        IpAddr::V6(v6) => match v6.to_ipv4_mapped() {
            Some(v4) => IpAddr::V4(v4),
            None => *ip,
        },
        IpAddr::V4(_) => *ip,
    };
    match ip {
        IpAddr::V4(v4) => {
            in_any(&ip, V4_PRIVATE)
                || v4.is_loopback()
                || v4.is_link_local()
                || v4.is_multicast()
                || in_any(&ip, &["240.0.0.0/4"])
                || v4.is_unspecified()
                || in_any(&ip, &["100.64.0.0/10"])
        }
        IpAddr::V6(v6) => {
            in_any(&ip, V6_PRIVATE)
                || v6.is_loopback()
                || in_any(&ip, &["fe80::/10"])
                || v6.is_multicast()
                || in_any(&ip, V6_RESERVED)
                || v6.is_unspecified()
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn networks() {
        let n = Net::parse("203.0.113.7/24").unwrap();
        assert!(n.contains(&"203.0.113.10".parse().unwrap()));
        assert!(!n.contains(&"::ffff:203.0.113.10".parse().unwrap()));
        let m = Net::parse("10.0.0.0/255.0.0.0").unwrap();
        assert!(m.contains(&"10.9.9.9".parse().unwrap()));
        assert!(Net::parse("10.0.0.0/33").is_none());
        assert!(Net::parse("nope").is_none());
    }

    #[test]
    fn client_ip_walk() {
        let trusted = parse_networks(&["10.0.0.0/8".to_string()]);
        assert_eq!(
            client_ip(
                Some("198.51.100.7, 203.0.113.10, 10.0.0.9"),
                Some("10.0.0.5"),
                &trusted
            )
            .as_deref(),
            Some("203.0.113.10")
        );
        assert_eq!(
            client_ip(Some("203.0.113.10"), Some("192.0.2.50"), &trusted).as_deref(),
            Some("192.0.2.50")
        );
    }

    #[test]
    fn blocked() {
        assert!(blocked_ip(&"127.0.0.1".parse().unwrap()));
        assert!(blocked_ip(&"::ffff:10.0.0.1".parse().unwrap()));
        assert!(blocked_ip(&"100.64.1.1".parse().unwrap()));
        assert!(!blocked_ip(&"8.8.8.8".parse().unwrap()));
    }
}
