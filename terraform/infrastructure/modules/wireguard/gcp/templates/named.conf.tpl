// BIND9 configuration — split-horizon DNS for ${domain}
// Managed by Terraform — do not edit manually

options {
    directory "/var/cache/bind";
    listen-on { any; };
    listen-on-v6 { none; };

    allow-query {
        127.0.0.0/8;
%{ for cidr in allow_query_cidrs ~}
        ${cidr};
%{ endfor ~}
    };

    // Forward non-authoritative queries (replaces dnsmasq forwarding)
    forwarders {
        8.8.8.8;
        8.8.4.4;
    };
    forward only;

    dnssec-validation no;
    recursion yes;
};

logging {
    channel default_log {
        syslog daemon;
        severity info;
        print-time yes;
        print-category yes;
    };
    category default { default_log; };
};

// TSIG key definitions (one per environment)
%{ for env, key in tsig_keys ~}
key "${key.keyname}" {
    algorithm hmac-sha256;
    secret "${key.secret}";
};

%{ endfor ~}

// ${domain} zone — split-horizon: answers only VPN clients and cluster pods.
//
// update-policy: each key may only change its own hostnames and their sub-names
// (_external-dns.<hostname>, _acme-challenge.<hostname>).
//
// A new hostname must be in bind9_allowed_names before ExternalDNS can create its records.
zone "${domain}" {
    type master;
    file "/var/lib/bind/${domain}.zone";
    update-policy {
%{ for env, key in tsig_keys ~}
%{ for hostname in lookup(allowed_names, env, []) ~}
        grant "${key.keyname}" subdomain "${hostname}." ANY;
%{ endfor ~}
%{ for txt_name in lookup(txt_ownership_names, env, []) ~}
        grant "${key.keyname}" name "${txt_name}." TXT;
%{ endfor ~}
%{ endfor ~}
    };
};
%{ if length(public_names) > 0 ~}

// Public hostnames that must resolve as the internet sees them (for example
// proxied through a CDN), not from the ${domain} zone above. A static-stub zone is the deepest
// match for these names, so named recurses to the public name servers instead of
// answering from its own data. A forward zone would not work here: named forwards
// only what it cannot answer locally, and it answers anything under ${domain}
// itself (NXDOMAIN if the record is missing).
%{ for hostname in public_names ~}
zone "${hostname}" {
    type static-stub;
    server-names {
%{ for ns in public_name_servers ~}
        "${ns}";
%{ endfor ~}
    };
};
%{ endfor ~}
%{ endif ~}
