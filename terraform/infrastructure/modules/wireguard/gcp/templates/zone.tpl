$ORIGIN ${domain}.
$TTL 300
@   IN  SOA ns.${domain}. admin.${domain}. (
            1       ; serial (BIND auto-increments on dynamic update)
            3600    ; refresh
            900     ; retry
            604800  ; expire
            300     ; minimum TTL
        )
    IN  NS  ns.${domain}.
ns  IN  A   127.0.0.1
