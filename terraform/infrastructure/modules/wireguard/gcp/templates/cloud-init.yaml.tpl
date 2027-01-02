#cloud-config
package_update: true
package_upgrade: true
packages:
  - wireguard
  - wireguard-tools
  - iptables
%{ if bind9_enabled ~}
  - bind9
%{ else ~}
  - dnsmasq
%{ endif ~}

write_files:
  - path: /etc/sysctl.d/99-wireguard.conf
    content: |
      net.ipv4.ip_forward=1
  - path: /tmp/wg0.b64
    content: "${wireguard_config_b64}"
    permissions: '0600'
  - path: /usr/local/sbin/wg-server-key.sh
    encoding: b64
    content: "${server_key_script_b64}"
    permissions: '0700'
  - path: /tmp/gke-routing.b64
    content: "${gke_routing_script_b64}"
    permissions: '0600'
  - path: /etc/systemd/system/gke-routing.service
    content: |
      [Unit]
      Description=GKE master routing setup
      After=network-online.target
      Wants=network-online.target

      [Service]
      Type=oneshot
      ExecStart=/usr/local/bin/gke-routing-setup.sh
      RemainAfterExit=yes

      [Install]
      WantedBy=multi-user.target
%{ if bind9_enabled ~}
  - path: /tmp/named.conf.b64
    content: "${bind9_named_conf_b64}"
    permissions: '0600'
  - path: /tmp/bind9.zone.b64
    content: "${bind9_zone_file_b64}"
    permissions: '0600'
%{ endif ~}

runcmd:
  - mkdir -p /etc/wireguard && base64 -d /tmp/wg0.b64 > /etc/wireguard/wg0.conf && chmod 600 /etc/wireguard/wg0.conf && rm /tmp/wg0.b64
  - base64 -d /tmp/gke-routing.b64 > /usr/local/bin/gke-routing-setup.sh && chmod 755 /usr/local/bin/gke-routing-setup.sh && rm /tmp/gke-routing.b64
  - sysctl -p /etc/sysctl.d/99-wireguard.conf
  - /usr/local/sbin/wg-server-key.sh
  - systemctl enable wg-quick@wg0
  - systemctl start wg-quick@wg0
  - sed -i 's/^[#]*DNSStubListener=.*/DNSStubListener=no/' /etc/systemd/resolved.conf
  - systemctl restart systemd-resolved
%{ if bind9_enabled ~}
  - mkdir -p /var/lib/bind
  - base64 -d /tmp/named.conf.b64 > /tmp/named.conf.new && mv /tmp/named.conf.new /etc/bind/named.conf && rm /tmp/named.conf.b64
  - "(test -f /var/lib/bind/${bind9_domain}.zone && named-checkzone ${bind9_domain} /var/lib/bind/${bind9_domain}.zone > /dev/null 2>&1) || base64 -d /tmp/bind9.zone.b64 > /var/lib/bind/${bind9_domain}.zone; rm -f /tmp/bind9.zone.b64"
  - chown -R bind:bind /var/lib/bind
  - systemctl enable named
  - systemctl restart named
%{ else ~}
  - systemctl enable dnsmasq
  - systemctl start dnsmasq
%{ endif ~}
  - /usr/local/bin/gke-routing-setup.sh
  - systemctl daemon-reload
  - systemctl enable gke-routing.service
